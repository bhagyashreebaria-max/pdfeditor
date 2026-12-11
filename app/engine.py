"""
Prism Composable Document Engine
---------------------------------
High-performance, memory-first PDF manipulation engine designed around 4 core primitives:
1. Compose   (Merge, slice, reorder, rotate, blank, N-up layout, crop)
2. Transform (Compress, grayscale, format convert, rasterize, linearize)
3. Protect   (Encrypt, decrypt, sanitize, redact, digital signature)
4. Inspect   (Structure telemetry, metadata, font inventory, visual/text diff)
Plus the atomic Pipeline executor for chained single-pass operations.
"""

from __future__ import annotations

import difflib
import csv
from io import BytesIO, StringIO
from html import escape as html_escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import regex as timeout_regex
import textwrap
from email import policy
from email.parser import BytesParser
from typing import Any, Sequence
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
import zipfile

import pymupdf as fitz
import pikepdf
from PIL import Image, ImageChops, ImageEnhance, ImageOps, ImageStat
import qrcode
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import signers
from pyhanko.sign.fields import MDPPerm, SigFieldSpec
from pyhanko.sign.general import SigningError
from pyhanko.sign.validation import validate_pdf_signature
from pyhanko.sign.validation.errors import SignatureValidationError

MAX_FILE_BYTES = 20 * 1024 * 1024 * 1024  # 20 GiB
STANDARD_PAGE_SIZES = {
    "a4": (595.28, 841.89),
    "letter": (612.0, 792.0),
    "legal": (612.0, 1008.0),
    "a3": (841.89, 1190.55),
    "a5": (419.53, 595.28),
}


class EngineError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _open_pdf(data: bytes | str | Path, password: str | None = None) -> fitz.Document:
    try:
        if isinstance(data, (str, Path)):
            doc = fitz.open(str(data))
        else:
            doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise EngineError(f"Invalid PDF data: {exc}", status_code=400) from exc

    if doc.is_encrypted:
        if not password or not doc.authenticate(password):
            doc.close()
            raise EngineError("Document is password protected or incorrect password provided.", status_code=401)
    return doc


def parse_page_range(range_str: str, total_pages: int) -> list[int]:
    """Parse expressions like '1-3, 5, 8-10' into 0-indexed page indices."""
    if not range_str or range_str.strip().lower() in ("all", "*"):
        return list(range(total_pages))
    
    indices = []
    tokens = [t.strip() for t in range_str.split(",") if t.strip()]
    for token in tokens:
        if "-" in token:
            parts = token.split("-", 1)
            try:
                start = int(parts[0])
                end = int(parts[1])
            except ValueError as exc:
                raise EngineError(f"Invalid page range token '{token}'") from exc
            if start < 1 or end > total_pages or start > end:
                raise EngineError(f"Page range '{token}' out of bounds (1-{total_pages})")
            indices.extend(range(start - 1, end))
        else:
            try:
                page_num = int(token)
            except ValueError as exc:
                raise EngineError(f"Invalid page number '{token}'") from exc
            if page_num < 1 or page_num > total_pages:
                raise EngineError(f"Page number {page_num} out of bounds (1-{total_pages})")
            indices.append(page_num - 1)
    return indices


# ---------------------------------------------------------------------------
# 1. COMPOSE PRIMITIVE
# ---------------------------------------------------------------------------

def engine_compose(
    files: Sequence[tuple[str, bytes]],
    plan: dict[str, Any] | None = None,
) -> tuple[bytes, str, str]:
    """
    Unified page arrangement and multi-document composition.
    Options in plan:
      - page_selection: "1-3, 5" or list of 1-based page indices; repeated indices duplicate pages
      - rotation: int (90, 180, 270) or dict {page_idx: rotation}
      - reverse: bool
      - insert_blanks: list of 1-based page positions to insert blank pages after
      - crop_margins: [left, top, right, bottom] in points
      - target_size: "a4", "letter", "legal"
      - nup: 1, 2, or 4 (pages per sheet)
      - watermark: {"text": str, "opacity": float, "font_size": float}
      - page_numbers: bool
      - crop_margins: [left, top, right, bottom] in points
      - header_text / footer_text: templates with {page} and {pages} placeholders
      - header_align / footer_align: "left", "center", or "right"
      - text_stamp: {"text": str, "anchor": str, "font_size": number, "color": hex, "opacity": number}
      - image_stamp: {"data": bytes, "anchor": str, "width_percent": number, "opacity": number}
      - qr_stamp: {"text": str, "anchor": str, "width_percent": number}
      - page_background: {"color": hex} (local engine only)
      - page_border: {"color": hex, "width": number}
      - bates_number: {"prefix": str, "suffix": str, "start": int, "digits": int, "page_selection": str}
    """
    if not files:
        raise EngineError("At least one document is required for composition.")

    plan = dict(plan or {})
    output_doc = fitz.open()

    # Step A: Load and merge input files
    for filename, data in files:
        if len(data) > MAX_FILE_BYTES:
            output_doc.close()
            raise EngineError(f"File '{filename}' exceeds {MAX_FILE_BYTES // (1024*1024)} MiB limit.", status_code=413)

        # Handle image input - visual A4 full-page scaling
        lower_name = filename.lower()
        if lower_name.endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")):
            try:
                img = Image.open(BytesIO(data))
                img_w, img_h = img.size

                # Standard A4: 595.28 x 841.89 points
                # Select A4 Landscape if image is landscape, else A4 Portrait
                if img_w > img_h:
                    a4_w, a4_h = 841.89, 595.28  # A4 Landscape
                else:
                    a4_w, a4_h = 595.28, 841.89  # A4 Portrait

                page = output_doc.new_page(width=a4_w, height=a4_h)

                # Visually fill the full A4 page, keeping aspect ratio centered
                stretch = plan.get("image_stretch", False)
                page.insert_image(
                    fitz.Rect(0, 0, a4_w, a4_h),
                    stream=data,
                    keep_proportion=not stretch,
                )
            except Exception as exc:
                output_doc.close()
                raise EngineError(f"Could not convert image '{filename}' to A4 PDF: {exc}") from exc
            continue

        doc = _open_pdf(data)
        try:
            output_doc.insert_pdf(doc)
        finally:
            doc.close()

    total_pages = output_doc.page_count
    if total_pages == 0:
        output_doc.close()
        raise EngineError("No valid pages were provided in the input documents.")

    # Step B: Page Selection & Reordering
    page_sel = plan.get("page_selection")
    if page_sel:
        if isinstance(page_sel, str):
            selected_indices = parse_page_range(page_sel, total_pages)
        elif isinstance(page_sel, (list, tuple)):
            selected_indices = [int(p) - 1 for p in page_sel if 1 <= int(p) <= total_pages]
        else:
            selected_indices = list(range(total_pages))
        
        if not selected_indices:
            output_doc.close()
            raise EngineError("Page selection resulted in 0 pages.")
        
        new_doc = fitz.open()
        for idx in selected_indices:
            new_doc.insert_pdf(output_doc, from_page=idx, to_page=idx)
        output_doc.close()
        output_doc = new_doc
        total_pages = output_doc.page_count

    # Step C: Reverse order if requested
    if plan.get("reverse", False):
        rev_doc = fitz.open()
        for idx in reversed(range(total_pages)):
            rev_doc.insert_pdf(output_doc, from_page=idx, to_page=idx)
        output_doc.close()
        output_doc = rev_doc

    # Step D: Insert Blank Pages
    insert_blanks = plan.get("insert_blanks")
    if insert_blanks and isinstance(insert_blanks, (list, tuple)):
        # Sort positions descending to preserve offsets
        sorted_positions = sorted([int(p) for p in insert_blanks if isinstance(p, (int, str)) and str(p).isdigit()], reverse=True)
        for pos in sorted_positions:
            if 0 <= pos <= output_doc.page_count:
                # Insert blank page with dimensions of previous page
                ref_page = output_doc[max(0, min(pos - 1, output_doc.page_count - 1))]
                rect = ref_page.rect
                output_doc.new_page(pno=pos, width=rect.width, height=rect.height)

    # Step E: Apply Rotations
    rot_val = plan.get("rotation")
    if rot_val:
        if isinstance(rot_val, int):
            for page in output_doc:
                page.set_rotation((page.rotation + rot_val) % 360)
        elif isinstance(rot_val, dict):
            for page_str, angle in rot_val.items():
                p_idx = int(page_str) - 1
                if 0 <= p_idx < output_doc.page_count:
                    output_doc[p_idx].set_rotation((output_doc[p_idx].rotation + int(angle)) % 360)

    # Step F: Resize or Crop
    crop_margins = plan.get("crop_margins")
    if crop_margins and len(crop_margins) == 4:
        try:
            left, top, right, bottom = (float(value) for value in crop_margins)
        except (TypeError, ValueError) as exc:
            output_doc.close()
            raise EngineError("Crop margins must be numeric point values.") from exc
        if any(value < 0 for value in (left, top, right, bottom)):
            output_doc.close()
            raise EngineError("Crop margins cannot be negative.")
        for page in output_doc:
            r = page.rect
            if left + right >= r.width or top + bottom >= r.height:
                output_doc.close()
                raise EngineError("Crop margins must leave a positive page width and height.")
            page.set_cropbox(fitz.Rect(r.x0 + left, r.y0 + top, r.x1 - right, r.y1 - bottom))

    target_size = plan.get("target_size")
    if target_size and str(target_size).lower() in STANDARD_PAGE_SIZES:
        tw, th = STANDARD_PAGE_SIZES[str(target_size).lower()]
        resized_doc = fitz.open()
        for page in output_doc:
            new_page = resized_doc.new_page(width=tw, height=th)
            rect = fitz.Rect(0, 0, tw, th)
            new_page.show_pdf_page(rect, output_doc, page.number)
        output_doc.close()
        output_doc = resized_doc

    # Step G: N-up Layout (2-up or 4-up)
    try:
        nup = int(plan.get("nup", 1))
    except (TypeError, ValueError) as exc:
        output_doc.close()
        raise EngineError("N-up layout must be 1, 2, or 4.") from exc
    if nup not in (1, 2, 4):
        output_doc.close()
        raise EngineError("N-up layout must be 1, 2, or 4.")
    if nup in (2, 4):
        nup_doc = fitz.open()
        sheet_width, sheet_height = (841.89, 595.28) if nup == 2 else (595.28, 841.89)
        columns = 2
        rows = nup // columns
        cell_width = sheet_width / columns
        cell_height = sheet_height / rows
        for start in range(0, output_doc.page_count, nup):
            sheet = nup_doc.new_page(width=sheet_width, height=sheet_height)
            for offset in range(nup):
                source_index = start + offset
                if source_index >= output_doc.page_count:
                    break
                column = offset % columns
                row = offset // columns
                cell = fitz.Rect(
                    column * cell_width,
                    row * cell_height,
                    (column + 1) * cell_width,
                    (row + 1) * cell_height,
                )
                sheet.show_pdf_page(cell, output_doc, source_index)
        output_doc.close()
        output_doc = nup_doc

    background = plan.get("page_background")
    if isinstance(background, dict):
        color_value = str(background.get("color", "#ffffff")).lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_value):
            output_doc.close()
            raise EngineError("Page background color must be a six-digit hexadecimal color.")
        color = tuple(int(color_value[index:index + 2], 16) / 255 for index in (0, 2, 4))
        for page in output_doc:
            page.draw_rect(page.rect, color=None, fill=color, overlay=False)

    watermark = plan.get("watermark")
    if isinstance(watermark, dict):
        watermark_text = str(watermark.get("text") or "").strip()
        if watermark_text:
            try:
                opacity = float(watermark.get("opacity", 0.18))
                font_size = float(watermark.get("font_size", 32))
            except (TypeError, ValueError) as exc:
                output_doc.close()
                raise EngineError("Watermark opacity and font size must be numeric.") from exc
            if not 0 <= opacity <= 1 or not 1 <= font_size <= 200:
                output_doc.close()
                raise EngineError("Watermark opacity must be between 0 and 1 and font size between 1 and 200.")

            for page in output_doc:
                rect = page.rect
                text_width = fitz.get_text_length(watermark_text, fontname="helv", fontsize=font_size)
                applied_size = font_size
                if text_width > rect.width - 36:
                    applied_size = max(1, font_size * (rect.width - 36) / text_width)
                    text_width = fitz.get_text_length(watermark_text, fontname="helv", fontsize=applied_size)
                x = max(18, (rect.width - text_width) / 2)
                page.insert_text(
                    (x, rect.height / 2),
                    watermark_text,
                    fontname="helv",
                    fontsize=applied_size,
                    color=(0.45, 0.48, 0.54),
                    fill_opacity=opacity,
                    overlay=True,
                )

    border = plan.get("page_border")
    if isinstance(border, dict):
        color_value = str(border.get("color", "#1f2937")).lstrip("#")
        try:
            border_width = float(border.get("width", 1))
        except (TypeError, ValueError) as exc:
            output_doc.close()
            raise EngineError("Page border width must be numeric.") from exc
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_value):
            output_doc.close()
            raise EngineError("Page border color must be a six-digit hexadecimal color.")
        if not 0.25 <= border_width <= 20:
            output_doc.close()
            raise EngineError("Page border width must be between 0.25 and 20 points.")
        color = tuple(int(color_value[index:index + 2], 16) / 255 for index in (0, 2, 4))
        for page in output_doc:
            page.draw_rect(page.rect + (-border_width / 2, -border_width / 2, border_width / 2, border_width / 2),
                           color=color, width=border_width, overlay=True)

    if plan.get("page_numbers"):
        page_total = output_doc.page_count
        for page_number, page in enumerate(output_doc, start=1):
            rect = page.rect
            label = f"{page_number} / {page_total}"
            label_width = fitz.get_text_length(label, fontname="helv", fontsize=9)
            page.insert_text(
                (max(12, rect.width - label_width - 18), rect.height - 16),
                label,
                fontname="helv",
                fontsize=9,
                color=(0.35, 0.38, 0.43),
                overlay=True,
            )

    bates = plan.get("bates_number")
    if isinstance(bates, dict):
        prefix = str(bates.get("prefix") or "")
        suffix = str(bates.get("suffix") or "")
        if len(prefix) > 64 or len(suffix) > 64:
            output_doc.close()
            raise EngineError("Bates prefix and suffix must each be 64 characters or fewer.")
        try:
            start = int(bates.get("start", 1))
            digits = int(bates.get("digits", 6))
        except (TypeError, ValueError) as exc:
            output_doc.close()
            raise EngineError("Bates starting number and digit count must be whole numbers.") from exc
        if start < 0 or start > 999_999_999_999 or not 1 <= digits <= 12:
            output_doc.close()
            raise EngineError("Bates start must be 0-999999999999 and digit count 1-12.")
        selection = str(bates.get("page_selection") or "").strip()
        selected_pages = set(parse_page_range(selection, output_doc.page_count)) if selection else set(range(output_doc.page_count))
        for page_index, page in enumerate(output_doc):
            if page_index not in selected_pages:
                continue
            label = f"{prefix}{start + page_index:0{digits}d}{suffix}"
            rect = page.rect
            width = fitz.get_text_length(label, fontname="helv", fontsize=9)
            if width > rect.width - 36:
                output_doc.close()
                raise EngineError("Bates number does not fit within the page width.")
            page.insert_text(
                (max(18, rect.width - width - 18), 30),
                label,
                fontname="helv",
                fontsize=9,
                color=(0.2, 0.2, 0.2),
                overlay=True,
            )

    page_total = output_doc.page_count
    for placement, baseline in (("header", None), ("footer", 16)):
        template = str(plan.get(f"{placement}_text") or "").strip()
        if not template:
            continue
        alignment = str(plan.get(f"{placement}_align", "left")).lower()
        if alignment not in ("left", "center", "right"):
            output_doc.close()
            raise EngineError(f"{placement.capitalize()} alignment must be left, center, or right.")
        for page_number, page in enumerate(output_doc, start=1):
            text = template.replace("{page}", str(page_number)).replace("{pages}", str(page_total))
            if len(text) > 512:
                output_doc.close()
                raise EngineError(f"{placement.capitalize()} text must be 512 characters or fewer.")
            rect = page.rect
            width = fitz.get_text_length(text, fontname="helv", fontsize=9)
            if width > rect.width - 36:
                output_doc.close()
                raise EngineError(f"{placement.capitalize()} text does not fit within the page width.")
            if alignment == "left":
                x = 18
            elif alignment == "center":
                x = (rect.width - width) / 2
            else:
                x = rect.width - width - 18
            y = rect.height - 24 if placement == "header" else baseline
            page.insert_text((x, y), text, fontname="helv", fontsize=9, color=(0.25, 0.28, 0.32))

    text_stamp = plan.get("text_stamp")
    if isinstance(text_stamp, dict):
        stamp_text = str(text_stamp.get("text") or "").strip()
        if stamp_text:
            anchor = str(text_stamp.get("anchor", "bottom-right")).lower()
            if anchor not in ("top-left", "top-right", "center", "bottom-left", "bottom-right"):
                output_doc.close()
                raise EngineError("Text stamp anchor must be a supported page corner or center.")
            try:
                font_size = float(text_stamp.get("font_size", 16))
                opacity = float(text_stamp.get("opacity", 0.8))
            except (TypeError, ValueError) as exc:
                output_doc.close()
                raise EngineError("Text stamp size and opacity must be numeric.") from exc
            if len(stamp_text) > 256 or not 6 <= font_size <= 96 or not 0 <= opacity <= 1:
                output_doc.close()
                raise EngineError("Text stamp must be 1-256 characters, font size 6-96, and opacity 0-1.")
            color_value = str(text_stamp.get("color", "#1f2937")).lstrip("#")
            if not re.fullmatch(r"[0-9a-fA-F]{6}", color_value):
                output_doc.close()
                raise EngineError("Text stamp color must be a six-digit hexadecimal color.")
            color = tuple(int(color_value[index:index + 2], 16) / 255 for index in (0, 2, 4))
            for page in output_doc:
                rect = page.rect
                width = fitz.get_text_length(stamp_text, fontname="helv", fontsize=font_size)
                if width > rect.width - 36:
                    output_doc.close()
                    raise EngineError("Text stamp does not fit within the page width.")
                x = 18 if anchor.endswith("left") else rect.width - width - 18
                if anchor == "center":
                    x = (rect.width - width) / 2
                y = rect.height - 24 if anchor.startswith("top") else 24
                if anchor == "center":
                    y = rect.height / 2
                page.insert_text(
                    (x, y),
                    stamp_text,
                    fontname="helv",
                    fontsize=font_size,
                    color=color,
                    fill_opacity=opacity,
                    overlay=True,
                )

    qr_stamp = plan.get("qr_stamp")
    if qr_stamp is not None:
        if plan.get("image_stamp"):
            output_doc.close()
            raise EngineError("Choose either an image stamp or a QR code stamp for one composition.")
        if not isinstance(qr_stamp, dict):
            output_doc.close()
            raise EngineError("QR code stamp options must be an object.")
        qr_text = str(qr_stamp.get("text") or "")
        if not qr_text.strip() or len(qr_text) > 2048:
            output_doc.close()
            raise EngineError("QR code stamp text must contain 1-2048 non-whitespace characters.")
        try:
            qr = qrcode.QRCode(
                error_correction=qrcode.constants.ERROR_CORRECT_H,
                box_size=8,
                border=4,
            )
            qr.add_data(qr_text)
            qr.make(fit=True)
            qr_image = qr.make_image(fill_color="black", back_color="white")
            qr_buffer = BytesIO()
            qr_image.save(qr_buffer, format="PNG")
        except Exception as exc:
            output_doc.close()
            raise EngineError("Could not encode the supplied text as a QR code.") from exc
        plan["image_stamp"] = {
            "data": qr_buffer.getvalue(),
            "anchor": qr_stamp.get("anchor", "bottom-right"),
            "width_percent": qr_stamp.get("width_percent", 18),
            "opacity": 1,
        }

    image_stamp = plan.get("image_stamp")
    if isinstance(image_stamp, dict):
        image_data = image_stamp.get("data")
        if not isinstance(image_data, bytes) or not image_data:
            output_doc.close()
            raise EngineError("Provide a PNG or JPEG image file for the image stamp.")
        anchor = str(image_stamp.get("anchor", "bottom-right")).lower()
        if anchor not in ("top-left", "top-right", "center", "bottom-left", "bottom-right"):
            output_doc.close()
            raise EngineError("Image stamp anchor must be a supported page corner or center.")
        try:
            width_percent = float(image_stamp.get("width_percent", 20))
            opacity = float(image_stamp.get("opacity", 0.8))
            stamp_image = Image.open(BytesIO(image_data))
            image_width, image_height = stamp_image.size
            image_format = stamp_image.format
        except Exception as exc:
            output_doc.close()
            raise EngineError("Image stamp must be a valid PNG or JPEG file.") from exc
        if image_format not in ("PNG", "JPEG") or image_width <= 0 or image_height <= 0:
            output_doc.close()
            raise EngineError("Image stamp must be a valid PNG or JPEG file.")
        if image_width * image_height > 40_000_000:
            output_doc.close()
            raise EngineError("Image stamp dimensions cannot exceed 40 megapixels.")
        if not 5 <= width_percent <= 80 or not 0 <= opacity <= 1:
            output_doc.close()
            raise EngineError("Image stamp width must be 5-80% of page width and opacity must be 0-1.")
        for page in output_doc:
            rect = page.rect
            width = rect.width * width_percent / 100
            height = width * image_height / image_width
            if height > rect.height - 36:
                height = rect.height - 36
                width = height * image_width / image_height
            x = 18 if anchor.endswith("left") else rect.width - width - 18
            if anchor == "center":
                x = (rect.width - width) / 2
            y = rect.height - height - 18 if anchor.startswith("top") else 18
            if anchor == "center":
                y = (rect.height - height) / 2
            page.insert_image(
                fitz.Rect(x, y, x + width, y + height),
                stream=image_data,
                overlay=True,
                alpha=opacity,
            )

    out_bytes = output_doc.tobytes(garbage=3, deflate=True)
    output_doc.close()
    return out_bytes, "application/pdf", "composed.pdf"


# ---------------------------------------------------------------------------
# 2. TRANSFORM PRIMITIVE
# ---------------------------------------------------------------------------

def _comic_dpi(options: dict[str, Any]) -> int:
    dpi = options.get("dpi", 150)
    if isinstance(dpi, bool) or not isinstance(dpi, int):
        raise EngineError("Comic archive DPI must be a whole number between 36 and 300.")
    if not 36 <= dpi <= 300:
        raise EngineError("Comic archive DPI must be between 36 and 300.")
    return dpi


def _pdf_to_cbz(data: bytes, options: dict[str, Any]) -> tuple[bytes, str, str]:
    dpi = _comic_dpi(options)
    doc = _open_pdf(data)
    try:
        if not doc.page_count:
            raise EngineError("CBZ export requires at least one PDF page.")
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            for page_number, page in enumerate(doc, start=1):
                scale = dpi / 72
                if page.rect.width * scale * page.rect.height * scale > 40_000_000:
                    raise EngineError(f"Page {page_number} exceeds the 40-megapixel CBZ render limit.")
                image = page.get_pixmap(dpi=dpi, alpha=False).tobytes("jpg")
                archive.writestr(f"page_{page_number:04d}.jpg", image)
        return buffer.getvalue(), "application/zip", "comic.cbz"
    finally:
        doc.close()


def _cbz_to_pdf(data: bytes, options: dict[str, Any]) -> tuple[bytes, str, str]:
    dpi = _comic_dpi(options)
    allowed_extensions = {".png", ".jpg", ".jpeg", ".webp"}
    max_archive_bytes = MAX_FILE_BYTES
    max_image_bytes = MAX_FILE_BYTES
    max_image_pixels = 40_000_000
    output = fitz.open()
    try:
        with zipfile.ZipFile(BytesIO(data), "r") as archive:
            members = archive.infolist()
            image_members = [
                member for member in members
                if not member.is_dir() and Path(member.filename).suffix.lower() in allowed_extensions
            ]
            if not image_members:
                raise EngineError("The CBZ archive contains no supported PNG, JPEG, or WebP pages.")
            if sum(member.file_size for member in image_members) > max_archive_bytes:
                raise EngineError("CBZ image data exceeds the 20 GiB uncompressed limit.")

            def natural_name(member: zipfile.ZipInfo) -> list[Any]:
                return [
                    (0, int(part)) if part.isdigit() else (1, part.casefold())
                    for part in re.split(r"(\d+)", Path(member.filename).name)
                ]

            for member in sorted(image_members, key=natural_name):
                safe_name = Path(member.filename).name
                if member.file_size > max_image_bytes:
                    raise EngineError(f"CBZ image '{safe_name}' exceeds the 20 GiB limit.")
                with archive.open(member, "r") as image_file:
                    image_bytes = image_file.read(max_image_bytes + 1)
                if len(image_bytes) > max_image_bytes:
                    raise EngineError(f"CBZ image '{safe_name}' exceeds the 20 GiB limit.")
                try:
                    with Image.open(BytesIO(image_bytes)) as image:
                        if image.format not in {"PNG", "JPEG", "WEBP"} or getattr(image, "n_frames", 1) != 1:
                            raise EngineError(f"CBZ page '{safe_name}' is not a single-frame PNG, JPEG, or WebP image.")
                        width, height = image.size
                        pixels = width * height
                        if pixels == 0 or pixels > max_image_pixels:
                            raise EngineError(f"CBZ page '{safe_name}' exceeds the 40-megapixel limit.")
                        image.load()
                        page_image = image.convert("RGB")
                        image_buffer = BytesIO()
                        page_image.save(image_buffer, format="PNG")
                except EngineError:
                    raise
                except (OSError, ValueError) as exc:
                    raise EngineError(f"Could not decode CBZ page '{safe_name}': {exc}") from exc

                page_width = width * 72 / dpi
                page_height = height * 72 / dpi
                if page_width > 14_400 or page_height > 14_400:
                    raise EngineError(f"CBZ page '{safe_name}' exceeds the PDF page-size limit.")
                page = output.new_page(width=page_width, height=page_height)
                page.insert_image(page.rect, stream=image_buffer.getvalue())

        return output.tobytes(garbage=3, deflate=True), "application/pdf", "comic.pdf"
    except zipfile.BadZipFile as exc:
        raise EngineError(f"Invalid CBZ archive: {exc}") from exc
    finally:
        output.close()


def _pdf_text_pages(data: bytes) -> list[str]:
    doc = _open_pdf(data)
    try:
        return [page.get_text("text") for page in doc]
    finally:
        doc.close()


def _office_text_pages(data: bytes, filename: str) -> list[str]:
    extension = Path(filename.replace("\\", "/")).suffix.lower()
    try:
        if extension == ".docx":
            from docx import Document

            document = Document(BytesIO(data))
            lines = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
            for table in document.tables:
                lines.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
            return ["\n".join(lines)]
        if extension == ".xlsx":
            from openpyxl import load_workbook

            workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                return [
                    f"{sheet.title}\n" + "\n".join(
                        " | ".join("" if value is None else str(value) for value in row)
                        for row in sheet.iter_rows(values_only=True)
                    )
                    for sheet in workbook.worksheets
                ]
            finally:
                workbook.close()
        if extension == ".pptx":
            from pptx import Presentation

            presentation = Presentation(BytesIO(data))
            return [
                "\n".join(
                    shape.text for shape in slide.shapes
                    if getattr(shape, "has_text_frame", False) and shape.text.strip()
                )
                for slide in presentation.slides
            ]
        if extension in {".odt", ".ods", ".odp"}:
            from odf.opendocument import load
            from odf.teletype import extractText
            from odf.text import P
            from odf.table import Table
            from odf.draw import Page

            document = load(BytesIO(data))
            if extension == ".odp":
                pages = document.getElementsByType(Page)
                return [extractText(page) for page in pages] or [""]
            if extension == ".ods":
                tables = document.getElementsByType(Table)
                return [extractText(table) for table in tables] or [""]
            paragraphs = document.getElementsByType(P)
            return ["\n".join(extractText(paragraph) for paragraph in paragraphs)]
    except Exception as exc:
        raise EngineError(f"Could not read {extension or 'document'} input: {exc}") from exc
    raise EngineError("Office-to-PDF accepts DOCX, XLSX, PPTX, ODT, ODS, or ODP files.")


class _HTMLTextExtractor(HTMLParser):
    _BLOCK_TAGS = {"address", "article", "br", "div", "h1", "h2", "h3", "h4", "li", "p", "section", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        elif not self._ignored_depth and tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1
        elif not self._ignored_depth and tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self.parts.append(data)


def _local_text_to_pdf(data: bytes, filename: str) -> tuple[bytes, str, str]:
    extension = Path(filename.replace("\\", "/")).suffix.lower()
    text = data.decode("utf-8-sig", errors="replace")
    title = Path(filename.replace("\\", "/")).name or "Imported text"
    if extension in {".html", ".htm"}:
        parser = _HTMLTextExtractor()
        parser.feed(text)
        text = "".join(parser.parts)
    elif extension in {".md", ".markdown"}:
        text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*[-*+]\s+", "• ", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*\d+\.\s+", "• ", text, flags=re.MULTILINE)
        text = re.sub(r"(```.*?```|~~~.*?~~~)", lambda match: match.group(0).strip("`~"), text, flags=re.DOTALL)
        text = re.sub(r"[*_~`]", "", text)
    elif extension == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(data)
        headers = [
            f"From: {message.get('from', '')}",
            f"To: {message.get('to', '')}",
            f"Subject: {message.get('subject', '')}",
            f"Date: {message.get('date', '')}",
        ]
        body = ""
        if message.is_multipart():
            plain_parts = [
                part.get_content()
                for part in message.walk()
                if part.get_content_type() == "text/plain" and not part.get_filename()
            ]
            body = "\n".join(str(part) for part in plain_parts)
        elif message.get_content_type() == "text/plain":
            body = str(message.get_content())
        elif message.get_content_type() == "text/html":
            parser = _HTMLTextExtractor()
            parser.feed(str(message.get_content()))
            body = "".join(parser.parts)
        text = "\n".join(headers) + "\n\n" + body
        title = str(message.get("subject") or title)
    else:
        raise EngineError("Local text-to-PDF accepts HTML, Markdown, or EML files; it does not fetch URLs.")
    return _render_text_pages([text], title), "application/pdf", "converted.pdf"


def _render_text_pages(pages: Sequence[str], title: str) -> bytes:
    output = fitz.open()
    try:
        for source_text in pages or [""]:
            wrapped_lines: list[str] = []
            for line in source_text.splitlines():
                wrapped_lines.extend(textwrap.wrap(line, width=92) or [""])
            if not wrapped_lines:
                wrapped_lines = [""]
            for start in range(0, len(wrapped_lines), 54):
                page = output.new_page(width=595.28, height=841.89)
                page.insert_text((48, 42), title[:100], fontsize=9, color=(0.35, 0.35, 0.35))
                content = "\n".join(wrapped_lines[start:start + 54])
                page.insert_textbox(
                    fitz.Rect(48, 60, 547, 790),
                    content,
                    fontsize=10,
                    fontname="helv",
                    lineheight=1.25,
                )
        return output.tobytes(garbage=3, deflate=True)
    finally:
        output.close()


def _safe_spreadsheet_text(value: str) -> str:
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


def _pdf_to_office(data: bytes, mode: str) -> tuple[bytes, str, str]:
    pages = _pdf_text_pages(data)
    output = BytesIO()
    if mode == "to_docx":
        from docx import Document

        document = Document()
        for page_number, text in enumerate(pages, start=1):
            document.add_heading(f"Page {page_number}", level=1)
            for paragraph in text.splitlines() or [""]:
                document.add_paragraph(paragraph)
        document.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "export.docx"
    if mode == "to_xlsx":
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Extracted text"
        sheet.append(["Page", "Text"])
        for page_number, text in enumerate(pages, start=1):
            for line in text.splitlines() or [""]:
                sheet.append([page_number, _safe_spreadsheet_text(line)])
        workbook.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "export.xlsx"
    if mode == "to_pptx":
        from pptx import Presentation
        from pptx.util import Inches, Pt

        presentation = Presentation()
        layout = presentation.slide_layouts[6]
        for page_number, text in enumerate(pages, start=1):
            slide = presentation.slides.add_slide(layout)
            textbox = slide.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(9), Inches(6.8))
            frame = textbox.text_frame
            frame.text = f"Page {page_number}\n{text}"
            frame.paragraphs[0].font.size = Pt(11)
        presentation.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.presentationml.presentation", "export.pptx"
    from odf.opendocument import OpenDocumentText, OpenDocumentSpreadsheet, OpenDocumentPresentation
    from odf.text import P
    from odf.table import Table, TableRow, TableCell
    from odf.draw import Page, Frame, TextBox
    from odf.style import MasterPage, PageLayout, PageLayoutProperties

    if mode == "to_odt":
        document = OpenDocumentText()
        for page_number, text in enumerate(pages, start=1):
            document.text.addElement(P(text=f"Page {page_number}"))
            for line in text.splitlines() or [""]:
                document.text.addElement(P(text=line))
        document.write(output)
        return output.getvalue(), "application/vnd.oasis.opendocument.text", "export.odt"
    if mode == "to_ods":
        document = OpenDocumentSpreadsheet()
        table = Table(name="Extracted text")
        document.spreadsheet.addElement(table)
        for page_number, text in enumerate(pages, start=1):
            for line in text.splitlines() or [""]:
                row = TableRow()
                table.addElement(row)
                for value in (str(page_number), _safe_spreadsheet_text(line)):
                    cell = TableCell(valuetype="string")
                    cell.addElement(P(text=value))
                    row.addElement(cell)
        document.write(output)
        return output.getvalue(), "application/vnd.oasis.opendocument.spreadsheet", "export.ods"
    if mode == "to_odp":
        document = OpenDocumentPresentation()
        page_layout = PageLayout(name="PrismPageLayout")
        page_layout.addElement(
            PageLayoutProperties(pagewidth="28cm", pageheight="21cm", printorientation="landscape")
        )
        document.automaticstyles.addElement(page_layout)
        master_page = MasterPage(name="PrismMaster", pagelayoutname="PrismPageLayout")
        document.masterstyles.addElement(master_page)
        for page_number, text in enumerate(pages, start=1):
            page = Page(name=f"Page{page_number}", masterpagename="PrismMaster")
            frame = Frame(name=f"Text{page_number}", x="1cm", y="1cm", width="24cm", height="18cm")
            textbox = TextBox()
            textbox.addElement(P(text=f"Page {page_number}\n{text}"))
            frame.addElement(textbox)
            page.addElement(frame)
            document.presentation.addElement(page)
        document.write(output)
        return output.getvalue(), "application/vnd.oasis.opendocument.presentation", "export.odp"
    raise EngineError(f"Unsupported PDF export mode '{mode}'.")


def engine_transform(
    data: bytes,
    options: dict[str, Any] | None = None,
    secondary_data: bytes | None = None,
) -> tuple[bytes, str, str]:
    """
    High-efficiency conversions, compressions, and visual transformations.
    Options:
      - mode: "auto_rename", "show_javascript", "compress", "grayscale", "adjust_colors", "overlay", "booklet", "to_single_page", "to_images", "to_cbz", "from_cbz", "to_text", "to_rtf", "to_xml", "to_markdown", "to_json", "to_csv", "to_html", "to_docx", "to_xlsx", "to_pptx", "to_odt", "to_ods", "to_odp", "office_to_pdf", "validate_signatures", "repair", "linearize", "metadata", "extract_pages", "split_pages", "split_even_odd", "split_by_count", "split_by_size", "split_by_text", "extract_tables", "bookmarks", "annotate", "fill_form", "flatten_forms", "delete_pages", "rotate_pages", "normalize_rotation", "resize_pages", "insert_blank_pages", "extract_images", "remove_images", "extract_attachments", "remove_attachments", "flatten_annotations", "remove_annotations", "remove_blank_pages", "crop_to_content", "split_ranges", "extract_fonts", "extract_links", "add_page_labels", "clear_page_labels", "reverse_pages", "replace_text", "remove_links", "add_attachment", "add_links", "export_annotations"
      - level: "high", "medium", "lossless" (for compress)
      - image_format: "png" or "jpeg" (for to_images)
      - dpi: int (default 150)
      - metadata: non-empty title, author, subject, keywords, or creator values to update
      - page_selection: page numbers/ranges, e.g. "1-3, 5" (for extract_pages)
      - bookmarks: [{"title": str, "page": int, "level": int}] (for bookmarks)
      - annotation_type: "highlight", "underline", "strikeout", or "note" (for annotate)
      - search_terms: list of text strings to annotate
      - note_text: comment content for note annotations
      - fields: mapping of text field names to values (for fill_form)
      - after_pages: 0-based insertion boundaries for blank pages (for insert_blank_pages)
      - page_size: "a4", "letter", or "legal" (for resize_pages)
      - angle: 90, 180, or 270 (for rotate_pages)
      - ranges: list of page range expressions (for split_ranges)
      - margin: points of padding (for crop_to_content)
      - label_style, label_prefix, first_page_number: page-label options (for add_page_labels)
      - search_terms, replacement_text: text replacement values (for replace_text)
      - attachment_name: safe filename for the file being attached (for add_attachment)
      - links: [{"page": int, "uri": str, "rect": [x0, y0, x1, y1]}] (for add_links)
      - brightness, contrast, saturation: adjustment factors from 0 to 3 (for adjust_colors)
      - secondary_data: second PDF for overlay mode
    """
    if not data:
        raise EngineError("Input document data is empty.")

    options = options or {}
    mode = str(options.get("mode", "compress")).lower()
    if mode == "text_to_pdf":
        return _local_text_to_pdf(data, str(options.get("input_filename") or ""))
    if mode == "office_to_pdf":
        filename = str(options.get("input_filename") or "")
        pages = _office_text_pages(data, filename)
        return _render_text_pages(pages, Path(filename.replace("\\", "/")).name or "Imported document"), "application/pdf", "converted.pdf"
    if mode in {"to_docx", "to_xlsx", "to_pptx", "to_odt", "to_ods", "to_odp"}:
        return _pdf_to_office(data, mode)

    if mode == "to_cbz":
        return _pdf_to_cbz(data, options)
    if mode == "from_cbz":
        return _cbz_to_pdf(data, options)

    if mode == "auto_rename":
        doc = _open_pdf(data)
        try:
            metadata = doc.metadata or {}
            candidate = str(metadata.get("title") or "").strip()
            if not candidate:
                candidate = next(
                    (line.strip() for line in doc[0].get_text("text").splitlines() if line.strip()),
                    "document",
                )
            filename = re.sub(r"[^A-Za-z0-9._-]+", "_", candidate).strip("._-")[:100].rstrip("._-")
            return data, "application/pdf", f"{filename or 'document'}.pdf"
        finally:
            doc.close()

    if mode == "show_javascript":
        scripts = []
        seen_objects = set()
        scanned_objects = 0
        total_script_bytes = 0

        def scan_object(value: Any, location: str, depth: int = 0) -> None:
            nonlocal scanned_objects, total_script_bytes
            if depth > 64:
                raise EngineError("JavaScript object nesting exceeds the inspection limit.")
            if isinstance(value, (pikepdf.Dictionary, pikepdf.Array, pikepdf.Stream)):
                object_id = getattr(value, "objgen", (0, 0))
                identity = object_id if object_id != (0, 0) else id(value)
                if identity in seen_objects:
                    return
                seen_objects.add(identity)
                scanned_objects += 1
                if scanned_objects > 100_000:
                    raise EngineError("PDF object count exceeds the JavaScript inspection limit.")
            if isinstance(value, pikepdf.Dictionary):
                if str(value.get("/S", "")) == "/JavaScript" and "/JS" in value:
                    source = value["/JS"]
                    raw = source.read_bytes() if isinstance(source, pikepdf.Stream) else str(source).encode("utf-8")
                    total_script_bytes += len(raw)
                    if total_script_bytes > 2 * 1024 * 1024:
                        raise EngineError("JavaScript content exceeds the 2 MiB inspection limit.")
                    scripts.append({
                        "location": location,
                        "code": raw.decode("utf-8", errors="replace"),
                    })
                for key, child in value.items():
                    scan_object(child, f"{location}/{key}", depth + 1)
            elif isinstance(value, pikepdf.Array):
                for index, child in enumerate(value):
                    scan_object(child, f"{location}[{index}]", depth + 1)

        try:
            with pikepdf.open(BytesIO(data), attempt_recovery=False) as pdf:
                scan_object(pdf.Root, "Catalog")
        except EngineError:
            raise
        except (pikepdf.PdfError, OSError, ValueError) as exc:
            raise EngineError(f"Could not inspect PDF JavaScript: {exc}") from exc
        report = {"script_count": len(scripts), "scripts": scripts, "executed": False}
        return json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", "javascript_report.json"

    if mode == "overlay":
        if not secondary_data:
            raise EngineError("Overlay requires a base PDF and a second overlay PDF.")
        base_doc = _open_pdf(data)
        overlay_doc = _open_pdf(secondary_data)
        try:
            if base_doc.page_count != overlay_doc.page_count:
                raise EngineError("Overlay PDFs must have the same number of pages.")
            for page_number, page in enumerate(base_doc):
                page.show_pdf_page(page.rect, overlay_doc, page_number, overlay=True)
            return base_doc.tobytes(garbage=3, deflate=True), "application/pdf", "overlay.pdf"
        finally:
            overlay_doc.close()
            base_doc.close()

    if mode in ("booklet", "to_single_page"):
        doc = _open_pdf(data)
        out_doc = fitz.open()
        try:
            if mode == "booklet":
                padded_page_count = ((doc.page_count + 3) // 4) * 4
                sheet_width, sheet_height = 841.89, 595.28
                half_width = sheet_width / 2
                for sheet_number in range(padded_page_count // 4):
                    page_pairs = (
                        (padded_page_count - 1 - 2 * sheet_number, 2 * sheet_number),
                        (2 * sheet_number + 1, padded_page_count - 2 - 2 * sheet_number),
                    )
                    for left_index, right_index in page_pairs:
                        sheet = out_doc.new_page(width=sheet_width, height=sheet_height)
                        for page_index, x0 in ((left_index, 0), (right_index, half_width)):
                            if page_index < doc.page_count:
                                target = fitz.Rect(x0, 0, x0 + half_width, sheet_height)
                                sheet.show_pdf_page(target, doc, page_index, keep_proportion=True)
                filename = "booklet.pdf"
            else:
                gap = 18.0
                page_width = max(page.rect.width for page in doc)
                page_height = sum(page.rect.height for page in doc) + gap * (doc.page_count - 1)
                if page_width > 14400 or page_height > 14400:
                    raise EngineError("A single-page export is limited to 14,400 points in either dimension; split the document first.")
                single_page = out_doc.new_page(width=page_width, height=page_height)
                y_offset = 0.0
                for page_number, page in enumerate(doc):
                    width, height = page.rect.width, page.rect.height
                    target = fitz.Rect((page_width - width) / 2, y_offset, (page_width + width) / 2, y_offset + height)
                    single_page.show_pdf_page(target, doc, page_number)
                    y_offset += height + gap
                filename = "single_page.pdf"
            return out_doc.tobytes(garbage=3, deflate=True), "application/pdf", filename
        finally:
            out_doc.close()
            doc.close()

    if mode == "extract_tables":
        doc = _open_pdf(data)
        try:
            buffer = BytesIO()
            table_count = 0
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for page_number, page in enumerate(doc, start=1):
                    finder = page.find_tables()
                    for table_number, table in enumerate(finder.tables, start=1):
                        rows = table.extract()
                        if not rows:
                            continue
                        text_buffer = StringIO(newline="")
                        writer = csv.writer(text_buffer, lineterminator="\n")
                        for row in rows:
                            safe_row = []
                            for value in row:
                                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                                    value = "'" + value
                                safe_row.append("" if value is None else value)
                            writer.writerow(safe_row)
                        archive.writestr(
                            f"page_{page_number}_table_{table_number}.csv",
                            text_buffer.getvalue().encode("utf-8-sig"),
                        )
                        table_count += 1
            if not table_count:
                raise EngineError("No tables could be detected in this PDF.")
            return buffer.getvalue(), "application/zip", "extracted_tables.zip"
        finally:
            doc.close()

    if mode == "remove_images":
        doc = _open_pdf(data)
        try:
            image_xrefs = {
                int(image_info[0])
                for page in doc
                for image_info in page.get_images(full=True)
                if int(image_info[0]) > 0
            }
            if not image_xrefs:
                raise EngineError("No embedded images were found in this PDF.")
            for page in doc:
                for image_info in page.get_images(full=True):
                    xref = int(image_info[0])
                    if xref in image_xrefs:
                        page.delete_image(xref)
                        image_xrefs.discard(xref)
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", "images_removed.pdf"
        finally:
            doc.close()

    if mode in ("extract_pages", "split_pages", "split_even_odd", "split_by_count"):
        doc = _open_pdf(data)
        try:
            if mode == "extract_pages":
                indices = parse_page_range(str(options.get("page_selection") or ""), doc.page_count)
                if not indices:
                    raise EngineError("Page selection resulted in 0 pages.")
                out_doc = fitz.open()
                try:
                    for index in indices:
                        out_doc.insert_pdf(doc, from_page=index, to_page=index)
                    return out_doc.tobytes(garbage=3, deflate=True), "application/pdf", "extracted_pages.pdf"
                finally:
                    out_doc.close()

            if mode == "split_even_odd":
                groups = (
                    ("odd_pages.pdf", list(range(0, doc.page_count, 2))),
                    ("even_pages.pdf", list(range(1, doc.page_count, 2))),
                )
                output_name = "split_even_odd.zip"
            elif mode == "split_by_count":
                raw_count = options.get("pages_per_file")
                try:
                    count_float = float(raw_count)
                    if isinstance(raw_count, bool) or not count_float.is_integer():
                        raise ValueError
                    pages_per_file = int(count_float)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise EngineError("Pages per output file must be a whole number.") from exc
                if not 1 <= pages_per_file <= doc.page_count:
                    raise EngineError(f"Pages per output file must be between 1 and {doc.page_count}.")
                groups = [
                    (
                        f"pages_{start + 1}-{min(start + pages_per_file, doc.page_count)}.pdf",
                        list(range(start, min(start + pages_per_file, doc.page_count))),
                    )
                    for start in range(0, doc.page_count, pages_per_file)
                ]
                output_name = "split_by_count.zip"
            else:
                groups = [
                    (f"page_{index + 1}.pdf", [index])
                    for index in range(doc.page_count)
                ]
                output_name = "split_pages.zip"

            buffer = BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for filename, indices in groups:
                    page_doc = fitz.open()
                    try:
                        for index in indices:
                            page_doc.insert_pdf(doc, from_page=index, to_page=index)
                        archive.writestr(filename, page_doc.tobytes(garbage=3, deflate=True))
                    finally:
                        page_doc.close()
            return buffer.getvalue(), "application/zip", output_name
        finally:
            doc.close()

    if mode == "split_ranges":
        doc = _open_pdf(data)
        try:
            ranges = options.get("ranges")
            if not isinstance(ranges, list) or not ranges:
                raise EngineError("Provide at least one page range to split.")
            buffer = BytesIO()
            used_names = set()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for index, expression in enumerate(ranges, start=1):
                    indices = parse_page_range(str(expression), doc.page_count)
                    if not indices:
                        raise EngineError(f"Page range {index} contains no pages.")
                    part = fitz.open()
                    try:
                        for page_index in indices:
                            part.insert_pdf(doc, from_page=page_index, to_page=page_index)
                        name = f"range_{index}.pdf"
                        while name in used_names:
                            name = f"range_{index}_{len(used_names)}.pdf"
                        used_names.add(name)
                        archive.writestr(name, part.tobytes(garbage=3, deflate=True))
                    finally:
                        part.close()
            return buffer.getvalue(), "application/zip", "split_ranges.zip"
        finally:
            doc.close()

    if mode in ("split_by_text", "split_by_size"):
        doc = _open_pdf(data)
        try:
            if mode == "split_by_text":
                marker = str(options.get("marker_text") or "").strip()
                if not marker or len(marker) > 256:
                    raise EngineError("Section divider text must contain 1-256 characters.")
                groups = []
                current_group = []
                marker = marker.casefold()
                for page_index, page in enumerate(doc):
                    if marker in page.get_text("text").casefold() and current_group:
                        groups.append(current_group)
                        current_group = []
                    current_group.append(page_index)
                if current_group:
                    groups.append(current_group)
                if len(groups) < 2:
                    raise EngineError("The divider text must appear on at least two pages to create multiple sections.")
                filename = "split_by_sections.zip"
            else:
                raw_size = options.get("max_size_mb", 10)
                try:
                    size_value = float(raw_size)
                    if isinstance(raw_size, bool) or not size_value.is_integer():
                        raise ValueError
                    max_bytes = int(size_value) * 1024 * 1024
                except (TypeError, ValueError, OverflowError) as exc:
                    raise EngineError("Maximum output size must be a whole number of megabytes.") from exc
                if not 1 <= max_bytes <= MAX_FILE_BYTES:
                    raise EngineError("Maximum output size must be between 1 MiB and 20 GiB.")
                groups = []
                current_doc = fitz.open()
                current_start = 0
                try:
                    for page_index in range(doc.page_count):
                        current_doc.insert_pdf(doc, from_page=page_index, to_page=page_index)
                        candidate = current_doc.tobytes(garbage=3, deflate=True)
                        if len(candidate) <= max_bytes:
                            continue
                        current_doc.delete_page(-1)
                        if not current_doc.page_count:
                            raise EngineError(
                                f"Page {page_index + 1} exceeds the selected {int(size_value)} MiB output limit."
                            )
                        groups.append((current_start, page_index, current_doc.tobytes(garbage=3, deflate=True)))
                        current_doc.close()
                        current_doc = fitz.open()
                        current_start = page_index
                        current_doc.insert_pdf(doc, from_page=page_index, to_page=page_index)
                        if len(current_doc.tobytes(garbage=3, deflate=True)) > max_bytes:
                            raise EngineError(
                                f"Page {page_index + 1} exceeds the selected {int(size_value)} MiB output limit."
                            )
                    if current_doc.page_count:
                        groups.append((current_start, doc.page_count, current_doc.tobytes(garbage=3, deflate=True)))
                finally:
                    current_doc.close()
                buffer = BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                    for start_page, end_page, payload in groups:
                        archive.writestr(f"pages_{start_page + 1}-{end_page}.pdf", payload)
                return buffer.getvalue(), "application/zip", "split_by_size.zip"

            buffer = BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for part_number, indices in enumerate(groups, start=1):
                    part = fitz.open()
                    try:
                        for page_index in indices:
                            part.insert_pdf(doc, from_page=page_index, to_page=page_index)
                        archive.writestr(
                            f"section_{part_number}_pages_{indices[0] + 1}-{indices[-1] + 1}.pdf",
                            part.tobytes(garbage=3, deflate=True),
                        )
                    finally:
                        part.close()
            return buffer.getvalue(), "application/zip", filename
        finally:
            doc.close()

    if mode in ("bookmarks", "remove_bookmarks"):
        doc = _open_pdf(data)
        try:
            if mode == "remove_bookmarks":
                if not doc.get_toc():
                    raise EngineError("The PDF does not contain bookmarks to remove.")
                doc.set_toc([])
                return doc.tobytes(garbage=3, deflate=True), "application/pdf", "bookmarks_removed.pdf"
            entries = options.get("bookmarks")
            if not isinstance(entries, list) or not entries:
                raise EngineError("Provide at least one bookmark entry.")
            toc = []
            for entry in entries:
                if not isinstance(entry, dict):
                    raise EngineError("Each bookmark must be an object with title and page fields.")
                title = str(entry.get("title") or "").strip()
                try:
                    page_number = int(entry.get("page"))
                    level = int(entry.get("level", 1))
                except (TypeError, ValueError) as exc:
                    raise EngineError("Bookmark page and level must be whole numbers.") from exc
                if not title or len(title) > 256:
                    raise EngineError("Bookmark titles must contain 1 to 256 characters.")
                if not 1 <= page_number <= doc.page_count:
                    raise EngineError(f"Bookmark page must be between 1 and {doc.page_count}.")
                if not 1 <= level <= 3:
                    raise EngineError("Bookmark nesting level must be between 1 and 3.")
                toc.append([level, title, page_number])
            doc.set_toc(toc)
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", "bookmarked.pdf"
        finally:
            doc.close()

    if mode == "annotate":
        doc = _open_pdf(data)
        try:
            annotation_type = str(options.get("annotation_type", "highlight")).lower()
            annotation_methods = {
                "highlight": "add_highlight_annot",
                "underline": "add_underline_annot",
                "strikeout": "add_strikeout_annot",
            }
            if annotation_type not in (*annotation_methods, "note"):
                raise EngineError("Annotation type must be highlight, underline, strikeout, or note.")
            raw_terms = options.get("search_terms")
            if not isinstance(raw_terms, list) or not raw_terms:
                raise EngineError("Provide at least one search term to annotate.")
            terms = list(dict.fromkeys(str(term).strip() for term in raw_terms if str(term).strip()))
            if not terms:
                raise EngineError("Search terms cannot be empty.")
            if len(terms) > 100 or any(len(term) > 200 for term in terms):
                raise EngineError("Provide at most 100 search terms, each no longer than 200 characters.")
            note_text = str(options.get("note_text") or "").strip()
            if annotation_type == "note" and not note_text:
                raise EngineError("Enter note text for note annotations.")
            if len(note_text) > 2000:
                raise EngineError("Note text must be 2000 characters or fewer.")

            annotation_count = 0
            for page in doc:
                for term in terms:
                    rectangles = page.search_for(term)
                    for rect in rectangles:
                        if annotation_type == "note":
                            annotation = page.add_text_annot(rect.tl, note_text)
                        else:
                            annotation = getattr(page, annotation_methods[annotation_type])(rect)
                        annotation.update()
                        annotation_count += 1
            if not annotation_count:
                raise EngineError("No matching text was found; no annotations were added.")
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", "annotated.pdf"
        finally:
            doc.close()

    if mode == "replace_text":
        doc = _open_pdf(data)
        try:
            raw_terms = options.get("search_terms")
            if not isinstance(raw_terms, list) or not raw_terms:
                raise EngineError("Provide at least one text term to replace.")
            terms = list(dict.fromkeys(str(term).strip() for term in raw_terms if str(term).strip()))
            if not terms or len(terms) > 100 or any(len(term) > 200 for term in terms):
                raise EngineError("Provide 1-100 search terms, each no longer than 200 characters.")
            replacement = str(options.get("replacement_text") or "")
            if len(replacement) > 200:
                raise EngineError("Replacement text must be 200 characters or fewer.")
            replaced = 0
            for page in doc:
                matches = []
                for term in terms:
                    for rect in page.search_for(term):
                        matches.append((rect, term))
                if not matches:
                    continue
                unique_matches = {}
                for rect, term in matches:
                    key = (round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2))
                    unique_matches.setdefault(key, (rect, term))
                for rect, _ in unique_matches.values():
                    page.add_redact_annot(rect, fill=(1, 1, 1), cross_out=False)
                page.apply_redactions(images=0, graphics=0)
                for rect, _ in unique_matches.values():
                    if replacement:
                        page.insert_text(
                            (rect.x0, rect.y1 - 2),
                            replacement,
                            fontname="helv",
                            fontsize=max(6, min(36, rect.height * 0.8)),
                            color=(0, 0, 0),
                            overlay=True,
                        )
                replaced += len(unique_matches)
            if not replaced:
                raise EngineError("No matching text was found; no replacement was made.")
            return doc.tobytes(garbage=4, deflate=True), "application/pdf", "text_replaced.pdf"
        finally:
            doc.close()

    if mode in ("fill_form", "flatten_forms"):
        doc = _open_pdf(data)
        try:
            widgets_by_name: dict[str, list[Any]] = {}
            for page in doc:
                for widget in page.widgets() or ():
                    widgets_by_name.setdefault(widget.field_name or "", []).append(widget)

            if mode == "fill_form":
                fields = options.get("fields")
                if not isinstance(fields, dict) or not fields:
                    raise EngineError("Provide a non-empty object of text field names and values.")
                invalid_names = [str(name) for name in fields if not str(name).strip()]
                if invalid_names:
                    raise EngineError("Form field names cannot be empty.")
                missing = [str(name) for name in fields if str(name) not in widgets_by_name]
                if missing:
                    raise EngineError(f"Unknown form field(s): {', '.join(missing[:10])}.")
                for raw_name, raw_value in fields.items():
                    name = str(raw_name)
                    matching_widgets = widgets_by_name[name]
                    if any(widget.field_type != fitz.PDF_WIDGET_TYPE_TEXT for widget in matching_widgets):
                        raise EngineError(f"Field '{name}' is not a text field; only text fields can be filled here.")
                    value = str(raw_value)
                    if len(value) > 5000:
                        raise EngineError(f"Value for field '{name}' exceeds 5000 characters.")
                    for widget in matching_widgets:
                        widget.field_value = value
                        widget.update()
                filename = "form_filled.pdf"
            else:
                if not widgets_by_name:
                    raise EngineError("The PDF contains no interactive form fields to flatten.")
                doc.bake(annots=False, widgets=True)
                filename = "form_flattened.pdf"
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", filename
        finally:
            doc.close()

    if mode in ("delete_pages", "rotate_pages", "normalize_rotation", "resize_pages", "insert_blank_pages"):
        doc = _open_pdf(data)
        try:
            if mode == "delete_pages":
                selection = str(options.get("page_selection") or "").strip()
                if not selection:
                    raise EngineError("Enter the page numbers or ranges to delete.")
                indices = sorted(set(parse_page_range(selection, doc.page_count)), reverse=True)
                if len(indices) >= doc.page_count:
                    raise EngineError("At least one page must remain in the document.")
                for index in indices:
                    doc.delete_page(index)
                filename = "pages_removed.pdf"
            elif mode == "rotate_pages":
                try:
                    angle = int(options.get("angle", 90))
                except (TypeError, ValueError) as exc:
                    raise EngineError("Rotation angle must be 90, 180, or 270 degrees.") from exc
                if angle not in (90, 180, 270):
                    raise EngineError("Rotation angle must be 90, 180, or 270 degrees.")
                indices = parse_page_range(str(options.get("page_selection") or ""), doc.page_count)
                for index in set(indices):
                    page = doc[index]
                    page.set_rotation((page.rotation + angle) % 360)
                filename = "pages_rotated.pdf"
            elif mode == "normalize_rotation":
                rotated_pages = [page for page in doc if page.rotation]
                if not rotated_pages:
                    raise EngineError("No pages have rotation metadata to normalize.")
                for page in rotated_pages:
                    page.remove_rotation()
                filename = "rotation_normalized.pdf"
            elif mode == "resize_pages":
                target = str(options.get("page_size", "a4")).lower()
                if target not in STANDARD_PAGE_SIZES:
                    raise EngineError("Page size must be A4, Letter, or Legal.")
                width, height = STANDARD_PAGE_SIZES[target]
                resized = fitz.open()
                for page in doc:
                    page_width, page_height = (width, height) if page.rect.width <= page.rect.height else (height, width)
                    new_page = resized.new_page(width=page_width, height=page_height)
                    new_page.show_pdf_page(new_page.rect, doc, page.number, keep_proportion=True)
                output = resized.tobytes(garbage=3, deflate=True)
                resized.close()
                return output, "application/pdf", f"resized_{target}.pdf"
            else:
                positions = options.get("after_pages")
                if not isinstance(positions, list) or not positions:
                    raise EngineError("Provide at least one insertion boundary in after_pages (0 inserts before page 1).")
                parsed_positions = []
                for value in positions:
                    try:
                        position = int(value)
                    except (TypeError, ValueError) as exc:
                        raise EngineError("Blank-page insertion positions must be whole page numbers.") from exc
                    if not 0 <= position <= doc.page_count:
                        raise EngineError(f"Blank-page insertion positions must be between 0 and {doc.page_count}.")
                    parsed_positions.append(position)
                for position in sorted(set(parsed_positions), reverse=True):
                    reference = doc[max(0, position - 1)]
                    rect = reference.rect
                    doc.new_page(pno=position, width=rect.width, height=rect.height)
                filename = "blank_pages_inserted.pdf"
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", filename
        finally:
            doc.close()

    if mode in ("remove_blank_pages", "crop_to_content", "add_page_labels", "clear_page_labels", "reverse_pages"):
        doc = _open_pdf(data)
        try:
            if mode == "remove_blank_pages":
                blank_pages = []
                for page in doc:
                    has_widgets = bool(list(page.widgets() or ()))
                    has_annotations = bool(list(page.annots() or ()))
                    has_content = bool(
                        page.get_text("text").strip()
                        or page.get_images(full=True)
                        or page.get_drawings()
                        or has_widgets
                        or has_annotations
                    )
                    if not has_content:
                        blank_pages.append(page.number)
                if not blank_pages:
                    raise EngineError("No blank pages were found.")
                if len(blank_pages) == doc.page_count:
                    raise EngineError("The PDF contains only blank pages; at least one page must remain.")
                for index in reversed(blank_pages):
                    doc.delete_page(index)
                filename = "blank_pages_removed.pdf"
            elif mode == "crop_to_content":
                try:
                    margin = float(options.get("margin", 18))
                except (TypeError, ValueError) as exc:
                    raise EngineError("Content crop margin must be a number of points.") from exc
                if not 0 <= margin <= 300:
                    raise EngineError("Content crop margin must be between 0 and 300 points.")
                for page in doc:
                    bounds = []
                    for block in page.get_text("blocks"):
                        if len(block) >= 5 and str(block[4]).strip():
                            bounds.append(fitz.Rect(block[:4]))
                    for image in page.get_images(full=True):
                        bounds.extend(page.get_image_rects(image[0]))
                    bounds.extend(drawing["rect"] for drawing in page.get_drawings() if not drawing["rect"].is_empty)
                    bounds.extend(annotation.rect for annotation in page.annots() or ())
                    bounds.extend(widget.rect for widget in page.widgets() or ())
                    if not bounds:
                        continue
                    content = bounds[0]
                    for rect in bounds[1:]:
                        content |= rect
                    content &= page.rect
                    if content.is_empty or content.is_infinite:
                        continue
                    cropped = fitz.Rect(
                        max(page.rect.x0, content.x0 - margin),
                        max(page.rect.y0, content.y0 - margin),
                        min(page.rect.x1, content.x1 + margin),
                        min(page.rect.y1, content.y1 + margin),
                    )
                    if cropped.width > 0 and cropped.height > 0:
                        page.set_cropbox(cropped)
                filename = "cropped_to_content.pdf"
            elif mode == "add_page_labels":
                style = str(options.get("label_style", "D"))
                if style not in ("D", "r", "R", "a", "A"):
                    raise EngineError("Page label style must be decimal, lowercase/uppercase Roman, or lowercase/uppercase alphabetic.")
                prefix = str(options.get("label_prefix") or "")
                if len(prefix) > 64:
                    raise EngineError("Page label prefix must be 64 characters or fewer.")
                try:
                    first_page_number = int(options.get("first_page_number", 1))
                except (TypeError, ValueError) as exc:
                    raise EngineError("First page label number must be a positive whole number.") from exc
                if first_page_number < 1:
                    raise EngineError("First page label number must be positive.")
                doc.set_page_labels([{
                    "startpage": 0,
                    "prefix": prefix,
                    "style": style,
                    "firstpagenum": first_page_number,
                }])
                filename = "page_labels_added.pdf"
            elif mode == "clear_page_labels":
                if not doc.get_page_labels():
                    raise EngineError("The PDF does not contain custom page labels.")
                doc.set_page_labels([])
                filename = "page_labels_cleared.pdf"
            else:
                if doc.page_count < 2:
                    raise EngineError("At least two pages are needed to reverse page order.")
                doc.select(list(reversed(range(doc.page_count))))
                filename = "pages_reversed.pdf"
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", filename
        finally:
            doc.close()

    if mode in ("extract_images", "extract_fonts", "extract_links", "extract_attachments", "remove_attachments", "flatten_annotations", "remove_annotations", "remove_links", "add_attachment", "add_links", "export_annotations"):
        doc = _open_pdf(data)
        try:
            if mode == "add_links":
                links = options.get("links")
                if not isinstance(links, list) or not links:
                    raise EngineError("Provide at least one link with a page, URI, and rectangle.")
                if len(links) > 500:
                    raise EngineError("A maximum of 500 links can be added per operation.")
                for entry in links:
                    if not isinstance(entry, dict):
                        raise EngineError("Each link must be an object.")
                    raw_page = entry.get("page")
                    try:
                        numeric_page = float(raw_page)
                        if isinstance(raw_page, bool) or not numeric_page.is_integer():
                            raise ValueError
                        page_number = int(numeric_page)
                    except (TypeError, ValueError, OverflowError) as exc:
                        raise EngineError("Each link page must be a whole number.") from exc
                    if not 1 <= page_number <= doc.page_count:
                        raise EngineError(f"Link page must be between 1 and {doc.page_count}.")
                    uri = str(entry.get("uri") or "").strip()
                    try:
                        parsed_uri = urlsplit(uri)
                    except ValueError as exc:
                        raise EngineError("Link URI must use http, https, or mailto.") from exc
                    if (
                        parsed_uri.scheme not in ("http", "https", "mailto")
                        or (parsed_uri.scheme in ("http", "https") and not parsed_uri.netloc)
                        or (parsed_uri.scheme == "mailto" and not parsed_uri.path)
                    ):
                        raise EngineError("Link URI must use http, https, or mailto.")
                    raw_rect = entry.get("rect")
                    if not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
                        raise EngineError("Each link rectangle must contain four coordinates.")
                    try:
                        rect = fitz.Rect(*(float(value) for value in raw_rect))
                    except (TypeError, ValueError) as exc:
                        raise EngineError("Link coordinates must be numeric.") from exc
                    page = doc[page_number - 1]
                    if rect.is_empty or rect.is_infinite or (rect & page.rect) != rect:
                        raise EngineError(f"Link rectangle must be a positive area within page {page_number}.")
                    page.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": uri})
                return doc.tobytes(garbage=3, deflate=True), "application/pdf", "links_added.pdf"
            if mode == "export_annotations":
                records = []
                for page_number, page in enumerate(doc, start=1):
                    for annotation in page.annots() or ():
                        records.append({
                            "page": page_number,
                            "type": annotation.type[1],
                            "rect": [round(float(value), 2) for value in annotation.rect],
                            "content": annotation.info.get("content", ""),
                            "author": annotation.info.get("title", ""),
                            "subject": annotation.info.get("subject", ""),
                        })
                return json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", "annotations.json"
            if mode == "add_attachment":
                attachment_data = options.get("attachment_data")
                attachment_name = str(options.get("attachment_name") or "").replace("\\", "/").rsplit("/", 1)[-1]
                if not isinstance(attachment_data, bytes) or not attachment_data:
                    raise EngineError("Select a non-empty file to attach.")
                if not attachment_name or attachment_name in (".", "..") or len(attachment_name) > 255:
                    raise EngineError("Attachment filename must be 1-255 characters.")
                doc.embfile_add(attachment_name, attachment_data)
                return doc.tobytes(garbage=3, deflate=True), "application/pdf", "attachment_added.pdf"
            if mode == "extract_images":
                image_xrefs = []
                seen = set()
                for page in doc:
                    for image_info in page.get_images(full=True):
                        xref = int(image_info[0])
                        if xref not in seen:
                            seen.add(xref)
                            image_xrefs.append(xref)
                if not image_xrefs:
                    raise EngineError("No embedded images were found in this PDF.")
                buffer = BytesIO()
                used_names = set()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                    for index, xref in enumerate(image_xrefs, start=1):
                        image = doc.extract_image(xref)
                        extension = image.get("ext", "bin")
                        filename = f"image_{index}.{extension}"
                        while filename in used_names:
                            index += 1
                            filename = f"image_{index}.{extension}"
                        used_names.add(filename)
                        archive.writestr(filename, image["image"])
                return buffer.getvalue(), "application/zip", "extracted_images.zip"
            if mode == "extract_fonts":
                fonts = {}
                for page_number in range(doc.page_count):
                    for font_info in doc.get_page_fonts(page_number, full=True):
                        xref = int(font_info[0])
                        if not xref or xref in fonts:
                            continue
                        base_name, extension, font_type, content = doc.extract_font(xref)
                        if content:
                            safe_base_name = re.sub(r"[^A-Za-z0-9._-]+", "_", base_name or "font").strip("._") or "font"
                            base_filename = f"{safe_base_name}.{extension or 'bin'}"
                            filename = base_filename
                            suffix = 2
                            while filename in fonts:
                                filename = f"{safe_base_name}_{suffix}.{extension or 'bin'}"
                                suffix += 1
                            fonts[filename] = content
                if not fonts:
                    raise EngineError("No extractable embedded fonts were found in this PDF.")
                buffer = BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                    for filename, content in fonts.items():
                        archive.writestr(filename, content)
                return buffer.getvalue(), "application/zip", "extracted_fonts.zip"
            if mode == "extract_links":
                links = []
                for page_number, page in enumerate(doc, start=1):
                    for link in page.get_links():
                        entry = {key: value for key, value in link.items() if key != "xref"}
                        entry["page"] = page_number
                        links.append(entry)
                return json.dumps(links, ensure_ascii=False, indent=2, default=str).encode("utf-8"), "application/json", "document_links.json"
            if mode == "remove_links":
                removed = 0
                for page in doc:
                    page_links = list(page.get_links())
                    for link in page_links:
                        page.delete_link(link)
                        removed += 1
                if not removed:
                    raise EngineError("No links were found in this PDF.")
                return doc.tobytes(garbage=3, deflate=True), "application/pdf", "links_removed.pdf"
            if mode == "extract_attachments":
                names = doc.embfile_names()
                if not names:
                    raise EngineError("No embedded file attachments were found in this PDF.")
                buffer = BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                    used_names = set()
                    for index, name in enumerate(names, start=1):
                        safe_name = str(name).replace("\\", "/").rsplit("/", 1)[-1] or f"attachment_{index}"
                        base, extension = os.path.splitext(safe_name)
                        candidate = safe_name
                        suffix = 2
                        while candidate in used_names:
                            candidate = f"{base}_{suffix}{extension}"
                            suffix += 1
                        used_names.add(candidate)
                        archive.writestr(candidate, doc.embfile_get(name))
                return buffer.getvalue(), "application/zip", "extracted_attachments.zip"
            if mode == "remove_attachments":
                names = doc.embfile_names()
                if not names:
                    raise EngineError("No embedded file attachments were found in this PDF.")
                for name in names:
                    doc.embfile_del(name)
                filename = "attachments_removed.pdf"
            elif mode == "remove_annotations":
                removed = 0
                for page in doc:
                    for annotation in list(page.annots() or ()):
                        page.delete_annot(annotation)
                        removed += 1
                if not removed:
                    raise EngineError("No annotations were found in this PDF.")
                filename = "annotations_removed.pdf"
            else:
                if not any(list(page.annots() or ()) for page in doc):
                    raise EngineError("No annotations were found in this PDF.")
                doc.bake(annots=True, widgets=False)
                filename = "annotations_flattened.pdf"
            return doc.tobytes(garbage=3, deflate=True), "application/pdf", filename
        finally:
            doc.close()

    if mode == "compress":
        level = options.get("level", "medium").lower()
        doc = _open_pdf(data)
        try:
            if level == "high":
                # Downsample images within the document
                for page in doc:
                    for img_info in page.get_images():
                        xref = img_info[0]
                        try:
                            base_img = doc.extract_image(xref)
                            if base_img and "image" in base_img:
                                pil_img = Image.open(BytesIO(base_img["image"]))
                                if pil_img.width > 1200 or pil_img.height > 1200:
                                    pil_img.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
                                    buf = BytesIO()
                                    pil_img.convert("RGB").save(buf, format="JPEG", quality=75, optimize=True)
                                    doc.update_stream(xref, buf.getvalue())
                        except Exception:
                            pass
                out_bytes = doc.tobytes(garbage=4, deflate=True, clean=True)
            elif level == "lossless":
                out_bytes = doc.tobytes(garbage=3, deflate=True)
            else:  # balanced medium
                out_bytes = doc.tobytes(garbage=4, deflate=True, clean=True)
        finally:
            doc.close()
        return out_bytes, "application/pdf", "compressed.pdf"

    elif mode == "adjust_colors":
        try:
            dpi = int(options.get("dpi", 150))
            brightness = float(options.get("brightness", 1))
            contrast = float(options.get("contrast", 1))
            saturation = float(options.get("saturation", 1))
        except (TypeError, ValueError) as exc:
            raise EngineError("Color adjustment values must be numeric.") from exc
        if not 36 <= dpi <= 300:
            raise EngineError("Color adjustment resolution must be between 36 and 300 DPI.")
        if any(not 0 <= value <= 3 for value in (brightness, contrast, saturation)):
            raise EngineError("Brightness, contrast, and saturation factors must be between 0 and 3.")
        doc = _open_pdf(data)
        out_doc = fitz.open()
        try:
            for page in doc:
                estimated_pixels = page.rect.width * page.rect.height * (dpi / 72) ** 2
                if estimated_pixels > 40_000_000:
                    raise EngineError("Color adjustment would exceed 40 megapixels on a page; lower the resolution.")
                pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                image = ImageEnhance.Brightness(image).enhance(brightness)
                image = ImageEnhance.Contrast(image).enhance(contrast)
                image = ImageEnhance.Color(image).enhance(saturation)
                buffer = BytesIO()
                image.save(buffer, format="PNG")
                output_page = out_doc.new_page(width=page.rect.width, height=page.rect.height)
                output_page.insert_image(output_page.rect, stream=buffer.getvalue())
            return out_doc.tobytes(garbage=3, deflate=True), "application/pdf", "color_adjusted.pdf"
        finally:
            out_doc.close()
            doc.close()

    elif mode == "grayscale":
        doc = _open_pdf(data)
        out_doc = fitz.open()
        try:
            dpi = int(options.get("dpi", 150))
            if not 36 <= dpi <= 600:
                raise EngineError("Grayscale DPI must be between 36 and 600.")
            for page in doc:
                pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
                img_data = pix.tobytes("png")
                img_doc = fitz.open(stream=img_data, filetype="png")
                rect = page.rect
                new_page = out_doc.new_page(width=rect.width, height=rect.height)
                new_page.insert_image(rect, stream=img_data)
                img_doc.close()
            out_bytes = out_doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()
            out_doc.close()
        return out_bytes, "application/pdf", "grayscale.pdf"

    elif mode in ("to_images", "pdf_to_images", "to_svg"):
        doc = _open_pdf(data)
        fmt = "svg" if mode == "to_svg" else str(options.get("image_format", "png")).lower()
        try:
            dpi = 150 if fmt == "svg" else int(options.get("dpi", 150))
        except (TypeError, ValueError) as exc:
            doc.close()
            raise EngineError("Image DPI must be a whole number between 36 and 600.") from exc
        if fmt not in ("png", "jpeg", "webp", "tiff", "svg"):
            doc.close()
            raise EngineError("Image format must be PNG, JPEG, WebP, TIFF, or SVG.")
        if fmt != "svg" and not 36 <= dpi <= 600:
            doc.close()
            raise EngineError("Image DPI must be between 36 and 600.")
        try:
            page_selection = options.get("page_selection")
            page_indices = parse_page_range(str(page_selection), doc.page_count) if page_selection else list(range(doc.page_count))
            if not page_indices:
                raise EngineError("Page selection resulted in 0 pages.")
        except EngineError:
            doc.close()
            raise

        def render_page(page_index: int) -> bytes:
            page = doc[page_index]
            if fmt == "svg":
                return page.get_svg_image(text_as_path=0).encode("utf-8")
            pixmap = page.get_pixmap(dpi=dpi)
            if fmt in ("png", "jpeg"):
                return pixmap.tobytes("jpg" if fmt == "jpeg" else fmt)
            image = Image.open(BytesIO(pixmap.tobytes("png")))
            buffer = BytesIO()
            if fmt == "webp":
                image.save(buffer, format="WEBP", quality=90, method=6)
            else:
                image.save(buffer, format="TIFF", compression="tiff_deflate")
            return buffer.getvalue()

        mime_by_format = {
            "png": "image/png",
            "jpeg": "image/jpeg",
            "webp": "image/webp",
            "tiff": "image/tiff",
            "svg": "image/svg+xml",
        }
        try:
            if len(page_indices) == 1:
                page_number = page_indices[0] + 1
                img_bytes = render_page(page_indices[0])
                doc.close()
                mime = mime_by_format[fmt]
                return img_bytes, mime, f"page_{page_number}.{fmt}"
            else:
                zip_buffer = BytesIO()
                with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                    for index in page_indices:
                        zf.writestr(f"page_{index + 1}.{fmt}", render_page(index))
                doc.close()
                return zip_buffer.getvalue(), "application/zip", "document_images.zip"
        except Exception:
            doc.close()
            raise

    elif mode in ("to_text", "pdf_to_text"):
        doc = _open_pdf(data)
        parts = []
        try:
            for i, page in enumerate(doc):
                text = page.get_text("text").strip()
                parts.append(f"--- Page {i+1} ---\n{text}")
            full_text = "\n\n".join(parts)
        finally:
            doc.close()
        return full_text.encode("utf-8"), "text/plain; charset=utf-8", "extracted_text.txt"

    elif mode == "to_csv":
        doc = _open_pdf(data)
        try:
            output = StringIO(newline="")
            writer = csv.writer(output, lineterminator="\n")
            writer.writerow(("page", "block", "x0", "y0", "x1", "y1", "text", "block_type"))
            for page_number, page in enumerate(doc, start=1):
                for block_number, block in enumerate(page.get_text("blocks"), start=1):
                    text = str(block[4]).strip()
                    if not text:
                        continue
                    if text.lstrip().startswith(("=", "+", "-", "@")):
                        text = "'" + text
                    writer.writerow((
                        page_number,
                        block_number,
                        *(round(float(value), 2) for value in block[:4]),
                        text,
                        int(block[6]) if len(block) > 6 else 0,
                    ))
            payload = output.getvalue().encode("utf-8-sig")
        finally:
            doc.close()
        return payload, "text/csv; charset=utf-8", "document_text.csv"

    elif mode == "to_xml":
        doc = _open_pdf(data)
        try:
            root = ET.Element("document", page_count=str(doc.page_count))
            for page_number, page in enumerate(doc, start=1):
                page_node = ET.SubElement(
                    root,
                    "page",
                    number=str(page_number),
                    width=f"{page.rect.width:.2f}",
                    height=f"{page.rect.height:.2f}",
                )
                for block_number, block in enumerate(page.get_text("blocks"), start=1):
                    text = str(block[4]).strip()
                    if not text:
                        continue
                    block_node = ET.SubElement(page_node, "block", number=str(block_number))
                    for key, value in zip(("x0", "y0", "x1", "y1"), block[:4]):
                        block_node.set(key, f"{float(value):.2f}")
                    block_node.text = text
            return ET.tostring(root, encoding="utf-8", xml_declaration=True), "application/xml; charset=utf-8", "document_text.xml"
        finally:
            doc.close()

    elif mode == "validate_signatures":
        try:
            reader = PdfFileReader(BytesIO(data), strict=False)
            signatures = []
            for embedded_signature in reader.embedded_signatures:
                try:
                    status = validate_pdf_signature(embedded_signature)
                except SignatureValidationError as exc:
                    signatures.append({
                        "field_name": embedded_signature.field_name,
                        "cryptographic_integrity_valid": False,
                        "certificate_trusted": False,
                        "overall_valid": False,
                        "validation_error": str(exc),
                    })
                    continue
                timestamp_status = status.timestamp_validity
                signatures.append({
                    "field_name": embedded_signature.field_name,
                    "cryptographic_integrity_valid": bool(status.intact and status.valid),
                    "certificate_trusted": bool(status.trusted),
                    "document_modifications_allowed": bool(status.docmdp_ok),
                    "signature_covers_entire_file": getattr(status.coverage, "name", "") == "ENTIRE_FILE",
                    "signer_reported_time": status.signer_reported_dt.isoformat() if status.signer_reported_dt else None,
                    "timestamp_present": timestamp_status is not None,
                    "timestamp_trusted": bool(timestamp_status and timestamp_status.trusted),
                    "overall_valid": bool(status.bottom_line),
                })
        except (ValueError, OSError) as exc:
            raise EngineError(f"Could not inspect PDF digital signatures: {exc}") from exc
        result = {
            "signature_count": len(signatures),
            "signatures": signatures,
            "trust_note": "Certificate trust depends on the validator's configured trust roots; cryptographic integrity and trust are reported separately.",
        }
        return json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", "signature_validation.json"

    elif mode == "to_rtf":
        def escape_rtf_text(text: str) -> str:
            escaped = []
            for character in text:
                codepoint = ord(character)
                if character in ("\\", "{", "}"):
                    escaped.append("\\" + character)
                elif character == "\n":
                    escaped.append("\\line ")
                elif character == "\r":
                    continue
                elif character == "\t":
                    escaped.append("\\tab ")
                elif codepoint < 32:
                    continue
                elif codepoint < 128:
                    escaped.append(character)
                else:
                    encoded = character.encode("utf-16-le")
                    for index in range(0, len(encoded), 2):
                        unit = int.from_bytes(encoded[index:index + 2], "little")
                        signed_unit = unit if unit < 32768 else unit - 65536
                        escaped.append(f"\\u{signed_unit}?")
            return "".join(escaped)

        doc = _open_pdf(data)
        try:
            page_text = []
            for page_number, page in enumerate(doc, start=1):
                blocks = [str(block[4]).strip() for block in page.get_text("blocks") if str(block[4]).strip()]
                page_text.append(f"Page {page_number}\\par " + "\\par ".join(escape_rtf_text(text) for text in blocks))
            payload = "{\\rtf1\\ansi\\ansicpg1252\\uc1{\\fonttbl{\\f0\\fswiss Arial;}}\\f0\\fs20 " + "\\page ".join(page_text) + "}"
            return payload.encode("ascii"), "application/rtf", "document_text.rtf"
        finally:
            doc.close()

    elif mode == "to_html":
        doc = _open_pdf(data)
        try:
            pages = []
            for page_number, page in enumerate(doc, start=1):
                blocks = []
                for block in page.get_text("blocks"):
                    text = str(block[4]).strip()
                    if not text:
                        continue
                    x0, y0, x1, y1 = (float(value) for value in block[:4])
                    font_size = max(6, min(72, y1 - y0))
                    blocks.append(
                        f'<div class="text-block" style="left:{x0:.2f}pt;top:{y0:.2f}pt;'
                        f'width:{max(1, x1 - x0):.2f}pt;font-size:{font_size:.2f}pt">'
                        f'{html_escape(text)}</div>'
                    )
                pages.append(
                    f'<section class="page" aria-label="Page {page_number}" '
                    f'style="width:{page.rect.width:.2f}pt;height:{page.rect.height:.2f}pt">'
                    + "".join(blocks)
                    + "</section>"
                )
            document_html = (
                "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>PDF text layout export</title><style>"
                "body{margin:0;padding:24px;background:#e8e8e8;font-family:Arial,sans-serif}"
                ".page{position:relative;margin:0 auto 24px;background:#fff;box-shadow:0 2px 8px #0003;overflow:hidden}"
                ".text-block{position:absolute;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.15}"
                "@media print{body{padding:0;background:#fff}.page{margin:0;box-shadow:none;page-break-after:always}}"
                "</style></head><body>"
                + "".join(pages)
                + "</body></html>"
            )
        finally:
            doc.close()
        return document_html.encode("utf-8"), "text/html; charset=utf-8", "document_text.html"

    elif mode == "to_json":
        doc = _open_pdf(data)
        try:
            pages = []
            for page_number, page in enumerate(doc, start=1):
                blocks = []
                for block in page.get_text("blocks"):
                    text = str(block[4]).strip()
                    if text:
                        blocks.append({
                            "bbox": [round(float(value), 2) for value in block[:4]],
                            "text": text,
                            "block_type": int(block[6]) if len(block) > 6 else 0,
                        })
                pages.append({
                    "page": page_number,
                    "width": round(page.rect.width, 2),
                    "height": round(page.rect.height, 2),
                    "blocks": blocks,
                })
            payload = {"page_count": doc.page_count, "pages": pages}
        finally:
            doc.close()
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", "document_text.json"

    elif mode in ("to_markdown", "pdf_to_markdown"):
        doc = _open_pdf(data)
        md_lines = ["# Document Text Export\n"]
        try:
            for i, page in enumerate(doc):
                md_lines.append(f"## Page {i+1}\n")
                blocks = page.get_text("blocks")
                for b in blocks:
                    text = b[4].strip()
                    if text:
                        md_lines.append(f"{text}\n")
            full_md = "\n".join(md_lines)
        finally:
            doc.close()
        return full_md.encode("utf-8"), "text/markdown; charset=utf-8", "document.md"

    elif mode == "repair":
        try:
            with pikepdf.open(BytesIO(data), attempt_recovery=True) as pdf:
                output = BytesIO()
                pdf.save(output, object_stream_mode=pikepdf.ObjectStreamMode.generate)
                return output.getvalue(), "application/pdf", "repaired.pdf"
        except Exception as exc:
            raise EngineError(f"PDF repair could not read this document: {exc}") from exc

    elif mode == "linearize":
        # Fast web view linearization via pikepdf
        try:
            with pikepdf.open(BytesIO(data)) as pdf:
                buf = BytesIO()
                pdf.save(buf, linearize=True)
                return buf.getvalue(), "application/pdf", "linearized.pdf"
        except Exception as exc:
            raise EngineError(f"Linearization error: {exc}") from exc

    elif mode == "metadata":
        doc = _open_pdf(data)
        try:
            metadata = doc.metadata or {}
            updates = {}
            for key in ("title", "author", "subject", "keywords", "creator"):
                value = options.get(key)
                if value is not None and str(value).strip():
                    normalized = str(value).strip()
                    if len(normalized) > 512:
                        raise EngineError(f"Metadata field '{key}' must be 512 characters or fewer.")
                    updates[key] = normalized
            if not updates:
                raise EngineError("Provide at least one non-empty metadata field to update.")
            metadata.update(updates)
            doc.set_metadata(metadata)
            out_bytes = doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()
        return out_bytes, "application/pdf", "metadata_updated.pdf"

    else:
        raise EngineError(f"Unsupported transformation mode '{mode}'")


# ---------------------------------------------------------------------------
# 3. PROTECT PRIMITIVE
# ---------------------------------------------------------------------------

def engine_protect(
    data: bytes,
    options: dict[str, Any] | None = None,
    cert_data: bytes | None = None,
) -> tuple[bytes, str, str]:
    """
    Security, integrity, encryption, and redaction operations.
    Options:
      - mode: "encrypt", "decrypt", "sanitize", "redact", "regex_redact", "manual_redact", "sign"
      - password: str (for encrypt/decrypt/sign)
      - owner_password: str (for encrypt)
      - allow_printing: bool (default True)
      - allow_copying: bool (default True)
      - redact_terms: list of strings to redact
      - regex_patterns: list of regular expressions to redact (for regex_redact)
      - redactions: list of {"page": int, "rect": [x0, y0, x1, y1]} (for manual_redact)
      - cert_password: str (for sign)
    """
    if not data:
        raise EngineError("Input document data is empty.")

    options = options or {}
    mode = str(options.get("mode", "encrypt")).lower()

    if mode == "encrypt":
        user_pw = str(options.get("password") or "")
        owner_pw = str(options.get("owner_password") or user_pw)
        if not user_pw and not owner_pw:
            raise EngineError("Encryption requires a password.")
        
        allow_print = options.get("allow_printing", True)
        allow_copy = options.get("allow_copying", True)
        
        perm = fitz.PDF_PERM_ACCESSIBILITY
        if allow_print:
            perm |= fitz.PDF_PERM_PRINT
        if allow_copy:
            perm |= fitz.PDF_PERM_COPY

        doc = _open_pdf(data)
        try:
            out_bytes = doc.tobytes(
                encryption=fitz.PDF_ENCRYPT_AES_256,
                user_pw=user_pw,
                owner_pw=owner_pw,
                permissions=perm,
            )
        finally:
            doc.close()
        return out_bytes, "application/pdf", "encrypted.pdf"

    elif mode == "decrypt":
        password = str(options.get("password") or "")
        doc = _open_pdf(data, password=password)
        try:
            out_bytes = doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE)
        finally:
            doc.close()
        return out_bytes, "application/pdf", "decrypted.pdf"

    elif mode == "sanitize":
        doc = _open_pdf(data)
        try:
            doc.set_metadata({})
            for page in doc:
                links = page.get_links()
                for link in links:
                    page.delete_link(link)
                ann = page.first_annot
                while ann:
                    nxt = ann.next
                    page.delete_annot(ann)
                    ann = nxt
            doc.del_xml_metadata()
            for name in doc.embfile_names():
                doc.embfile_del(name)
            out_bytes = doc.tobytes(garbage=4, deflate=True, clean=True)
        finally:
            doc.close()

        try:
            with pikepdf.open(BytesIO(out_bytes)) as pdf:
                root = pdf.Root
                for key in ("/OpenAction", "/AA", "/Metadata", "/AF"):
                    if key in root:
                        del root[key]
                names = root.get("/Names")
                if names is not None:
                    for key in ("/JavaScript", "/EmbeddedFiles"):
                        if key in names:
                            del names[key]
                    if len(names) == 0:
                        del root["/Names"]
                form = root.get("/AcroForm")
                if form is not None:
                    if "/XFA" in form:
                        del form["/XFA"]

                    def remove_field_actions(fields):
                        for field in fields:
                            for key in ("/AA", "/A", "/JS", "/EF", "/AF"):
                                if key in field:
                                    del field[key]
                            children = field.get("/Kids")
                            if children is not None:
                                remove_field_actions(children)

                    fields = form.get("/Fields")
                    if fields is not None:
                        remove_field_actions(fields)
                for page in pdf.pages:
                    page_obj = page.obj
                    for key in ("/AA", "/Annots"):
                        if key in page_obj:
                            del page_obj[key]
                clean_buffer = BytesIO()
                pdf.save(clean_buffer, object_stream_mode=pikepdf.ObjectStreamMode.generate)
                out_bytes = clean_buffer.getvalue()
        except Exception as exc:
            raise EngineError(f"Document sanitization failed: {exc}") from exc
        return out_bytes, "application/pdf", "sanitized.pdf"

    elif mode in ("redact", "regex_redact", "manual_redact"):
        terms = options.get("redact_terms", [])
        if isinstance(terms, str):
            terms = [term.strip() for term in terms.split(",") if term.strip()]
        elif isinstance(terms, list):
            if any(not isinstance(term, str) for term in terms):
                raise EngineError("Redaction terms must be text values.")
            terms = [term.strip() for term in terms if term.strip()]
        else:
            raise EngineError("Redaction terms must be a list of text values.")
        raw_patterns = options.get("regex_patterns", [])
        if not isinstance(raw_patterns, list) or any(not isinstance(pattern, str) for pattern in raw_patterns):
            raise EngineError("Regex redaction patterns must be a list of text values.")
        patterns = [pattern for pattern in raw_patterns if pattern]
        if mode == "redact" and not terms:
            raise EngineError("Text redaction mode requires 'redact_terms'.")
        if mode == "regex_redact" and not patterns:
            raise EngineError("Regex redaction mode requires 'regex_patterns'.")
        if mode == "regex_redact" and (len(patterns) > 20 or any(len(pattern) > 128 for pattern in patterns)):
            raise EngineError("Regex redaction accepts at most 20 patterns of 128 characters each.")
        compiled_patterns = []
        if mode == "regex_redact":
            try:
                compiled_patterns = [timeout_regex.compile(pattern) for pattern in patterns]
            except timeout_regex.error as exc:
                raise EngineError(f"Invalid regex redaction pattern: {exc}") from exc
        redactions = options.get("redactions", [])
        if mode == "manual_redact" and (not isinstance(redactions, list) or not redactions):
            raise EngineError("Manual redaction requires a non-empty 'redactions' array.")
        doc = _open_pdf(data)
        try:
            pages_to_apply = set()
            if mode == "redact":
                for page_number, page in enumerate(doc):
                    for term in terms:
                        for rect in page.search_for(term):
                            page.add_redact_annot(rect, fill=(0, 0, 0))
                            pages_to_apply.add(page_number)
            elif mode == "regex_redact":
                for page_number, page in enumerate(doc):
                    for block in page.get_text("rawdict").get("blocks", []):
                        for line in block.get("lines", []):
                            chars = [
                                char
                                for span in line.get("spans", [])
                                for char in span.get("chars", [])
                            ]
                            text = "".join(char.get("c", "") for char in chars)
                            for pattern in compiled_patterns:
                                try:
                                    matches = pattern.finditer(text, timeout=0.05)
                                    for match in matches:
                                        if match.start() == match.end():
                                            continue
                                        rect = fitz.Rect(chars[match.start()]["bbox"])
                                        for char in chars[match.start() + 1:match.end()]:
                                            rect |= fitz.Rect(char["bbox"])
                                        page.add_redact_annot(rect, fill=(0, 0, 0))
                                        pages_to_apply.add(page_number)
                                except TimeoutError as exc:
                                    raise EngineError("A regex pattern exceeded its 50-millisecond per-line limit.") from exc
                if not pages_to_apply:
                    raise EngineError("No selectable text matched the supplied regex patterns.")
            else:
                for index, redaction in enumerate(redactions, start=1):
                    if not isinstance(redaction, dict):
                        raise EngineError(f"Redaction {index} must be an object with page and rect fields.")
                    raw_page = redaction.get("page")
                    if isinstance(raw_page, bool) or not isinstance(raw_page, int) or not 1 <= raw_page <= doc.page_count:
                        raise EngineError(f"Redaction {index} page must be an integer from 1 to {doc.page_count}.")
                    raw_rect = redaction.get("rect")
                    if not isinstance(raw_rect, list) or len(raw_rect) != 4:
                        raise EngineError(f"Redaction {index} rect must contain four PDF-point coordinates.")
                    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in raw_rect):
                        raise EngineError(f"Redaction {index} coordinates must be numeric.")
                    coords = tuple(float(value) for value in raw_rect)
                    if not all(math.isfinite(value) for value in coords):
                        raise EngineError(f"Redaction {index} coordinates must be finite.")
                    rect = fitz.Rect(*coords)
                    page = doc[raw_page - 1]
                    if rect.is_empty or not page.rect.contains(rect):
                        raise EngineError(f"Redaction {index} must be a non-empty rectangle inside page {raw_page}.")
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                    pages_to_apply.add(raw_page - 1)
            for page_number in pages_to_apply:
                doc[page_number].apply_redactions()
            out_bytes = doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()
        if mode == "manual_redact":
            filename = "manual_redacted.pdf"
        elif mode == "regex_redact":
            filename = "regex_redacted.pdf"
        else:
            filename = "redacted.pdf"
        return out_bytes, "application/pdf", filename

    elif mode == "sign":
        if not cert_data:
            raise EngineError("Digital signing requires a PKCS#12 (.p12/.pfx) certificate file.")
        cert_pw = str(options.get("cert_password") or options.get("password") or "")
        try:
            signer = signers.SimpleSigner.load_pkcs12_data(
                pkcs12_bytes=cert_data,
                other_certs=(),
                passphrase=cert_pw.encode("utf-8") if cert_pw else None,
            )
            if signer is None:
                raise EngineError("Could not load signing key from the PKCS#12 certificate.")
            w = IncrementalPdfFileWriter(BytesIO(data))
            out_buf = BytesIO()
            signers.sign_pdf(
                w,
                signers.PdfSignatureMetadata(field_name="Signature1"),
                signer=signer,
                output=out_buf,
            )
            return out_buf.getvalue(), "application/pdf", "signed.pdf"
        except Exception as exc:
            raise EngineError(f"Digital signature failed: {exc}") from exc

    else:
        raise EngineError(f"Unsupported protect mode '{mode}'")


# ---------------------------------------------------------------------------
# 4. INSPECT PRIMITIVE
# ---------------------------------------------------------------------------

def engine_inspect(
    data: bytes,
    second_data: bytes | None = None,
) -> dict[str, Any]:
    """
    Structural telemetry, document intelligence, font inventory, and diff.
    """
    doc = _open_pdf(data)
    try:
        page_summaries = []
        font_set = set()
        img_count = 0
        for i, page in enumerate(doc):
            r = page.rect
            for font in page.get_fonts():
                font_set.add(font[3] if len(font) > 3 else font[0])
            images = page.get_images()
            img_count += len(images)
            page_summaries.append({
                "page": i + 1,
                "width": round(r.width, 2),
                "height": round(r.height, 2),
                "rotation": page.rotation,
                "images": len(images),
                "text_length": len(page.get_text("text").strip()),
            })

        meta = doc.metadata or {}
        report: dict[str, Any] = {
            "page_count": doc.page_count,
            "pdf_version": meta.get("format", ""),
            "is_encrypted": doc.is_encrypted,
            "metadata": {
                "title": meta.get("title", ""),
                "author": meta.get("author", ""),
                "subject": meta.get("subject", ""),
                "creator": meta.get("creator", ""),
                "producer": meta.get("producer", ""),
            },
            "fonts": sorted(list(font_set)),
            "total_images": img_count,
            "pages": page_summaries,
        }

        # If a second document is supplied, compute comparative telemetry
        if second_data:
            doc2 = _open_pdf(second_data)
            try:
                text1 = "\n".join(p.get_text("text") for p in doc)
                text2 = "\n".join(p.get_text("text") for p in doc2)
                diff = list(difflib.unified_diff(
                    text1.splitlines(),
                    text2.splitlines(),
                    fromfile="doc1.pdf",
                    tofile="doc2.pdf",
                    lineterm="",
                ))
                report["comparison"] = {
                    "doc1_pages": doc.page_count,
                    "doc2_pages": doc2.page_count,
                    "text_identical": text1 == text2,
                    "diff_lines_count": len(diff),
                    "diff_sample": diff[:40],
                }
                page_diffs = []
                comparison_size = (512, 724)
                for page_number in range(min(doc.page_count, doc2.page_count)):
                    rendered_pages = []
                    for source_page in (doc[page_number], doc2[page_number]):
                        scale = min(
                            comparison_size[0] / max(source_page.rect.width, 1),
                            comparison_size[1] / max(source_page.rect.height, 1),
                        )
                        pix = source_page.get_pixmap(
                            matrix=fitz.Matrix(scale, scale),
                            colorspace=fitz.csGRAY,
                            alpha=False,
                        )
                        image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
                        image.thumbnail(comparison_size, Image.Resampling.LANCZOS)
                        canvas = Image.new("L", comparison_size, 255)
                        canvas.paste(
                            image,
                            ((comparison_size[0] - image.width) // 2, (comparison_size[1] - image.height) // 2),
                        )
                        rendered_pages.append(canvas)
                    pixel_diff = ImageChops.difference(rendered_pages[0], rendered_pages[1])
                    histogram = pixel_diff.histogram()
                    pixel_count = comparison_size[0] * comparison_size[1]
                    changed_pixels = sum(histogram[17:])
                    mean_difference = sum(value * count for value, count in enumerate(histogram)) / pixel_count
                    page_diffs.append({
                        "page": page_number + 1,
                        "changed_pixel_percent": round(changed_pixels * 100 / pixel_count, 3),
                        "mean_absolute_difference_percent": round(mean_difference * 100 / 255, 3),
                    })
                    pixel_diff.close()
                    for image in rendered_pages:
                        image.close()
                report["visual_comparison"] = {
                    "page_counts_match": doc.page_count == doc2.page_count,
                    "compared_pages": len(page_diffs),
                    "rasterized_page_differences": page_diffs,
                    "note": "Visual metrics use downscaled grayscale renders; they are indicative, not a pixel-perfect certification.",
                }
            finally:
                doc2.close()

        return report
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# 5. ATOMIC COMPOSABLE PIPELINE
# ---------------------------------------------------------------------------

def engine_pipeline(
    files: Sequence[tuple[str, bytes]],
    recipe: list[dict[str, Any]],
    cert_data: bytes | None = None,
) -> tuple[bytes, str, str]:
    """
    Executes an arbitrary chain of verbs sequentially in memory.
    Example recipe:
      [
        {"verb": "compose", "options": {"page_selection": "1-5", "rotation": 90}},
        {"verb": "transform", "options": {"mode": "compress", "level": "medium"}},
        {"verb": "protect", "options": {"mode": "encrypt", "password": "secret"}}
      ]
    """
    if not files:
        raise EngineError("Pipeline requires at least one document.")
    if not recipe:
        # Default: compose inputs
        return engine_compose(files)

    current_data: bytes | None = None
    current_name = "output.pdf"
    current_mime = "application/pdf"

    for step in recipe:
        verb = step.get("verb", "").lower()
        options = step.get("options", {})

        if verb == "compose":
            if current_data is None:
                step_files = files
            else:
                step_files = [(current_name, current_data)]
            current_data, current_mime, current_name = engine_compose(step_files, options)

        elif verb == "transform":
            if current_data is None:
                current_data = files[0][1]
            current_data, current_mime, current_name = engine_transform(current_data, options)

        elif verb == "protect":
            if current_data is None:
                current_data = files[0][1]
            current_data, current_mime, current_name = engine_protect(current_data, options, cert_data=cert_data)

        else:
            raise EngineError(f"Unknown pipeline verb: '{verb}'")

    if current_data is None:
        raise EngineError("Pipeline produced no output.")
    return current_data, current_mime, current_name


def engine_batch(
    files: Sequence[tuple[str, bytes]],
    recipe: list[dict[str, Any]],
    cert_data: bytes | None = None,
) -> tuple[bytes, str, str]:
    """Run the same pipeline independently for each input and package all outcomes."""
    if not files:
        raise EngineError("Batch processing requires at least one document.")
    if len(files) > 64:
        raise EngineError("Batch processing accepts at most 64 input files.")
    if not recipe:
        raise EngineError("Batch processing requires at least one pipeline operation.")
    if not isinstance(recipe, list) or not all(isinstance(step, dict) for step in recipe):
        raise EngineError("Batch recipe must be a list of operation objects.")
    for step in recipe:
        verb = step.get("verb")
        options = step.get("options", {})
        if not isinstance(verb, str) or verb not in {"compose", "transform", "protect"} or not isinstance(options, dict):
            raise EngineError("Each batch step needs a supported verb and an options object.")

    manifest: list[dict[str, Any]] = []
    output_buffer = BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(output_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for source_name, payload in files:
            safe_source = Path(source_name.replace("\\", "/")).name or "document"
            try:
                file_recipe = [
                    {
                        **step,
                        "options": {
                            **step.get("options", {}),
                            **({"input_filename": safe_source} if step.get("verb") == "transform" else {}),
                        },
                    }
                    for step in recipe
                ]
                result, mime, output_name = engine_pipeline(
                    [(safe_source, payload)],
                    file_recipe,
                    cert_data=cert_data,
                )
                suffix = Path(output_name.replace("\\", "/")).suffix or ".bin"
                stem = Path(safe_source).stem or "document"
                candidate = f"{stem}_processed{suffix}"
                counter = 2
                while candidate.casefold() in used_names:
                    candidate = f"{stem}_processed_{counter}{suffix}"
                    counter += 1
                used_names.add(candidate.casefold())
                archive.writestr(candidate, result)
                manifest.append({
                    "input": safe_source,
                    "status": "succeeded",
                    "output": candidate,
                    "mime_type": mime,
                    "output_bytes": len(result),
                })
            except EngineError as exc:
                manifest.append({
                    "input": safe_source,
                    "status": "failed",
                    "error": exc.message,
                })

        archive.writestr(
            "manifest.json",
            json.dumps(
                {"results": manifest, "succeeded": sum(item["status"] == "succeeded" for item in manifest),
                 "failed": sum(item["status"] == "failed" for item in manifest)},
                ensure_ascii=False,
                indent=2,
            ),
        )
    return output_buffer.getvalue(), "application/zip", "batch_results.zip"
