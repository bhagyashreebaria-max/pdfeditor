import io
import json
import csv
import random
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import pymupdf as fitz
import pikepdf
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from PIL import Image, ImageChops
from fastapi.testclient import TestClient
from pyhanko.pdf_utils.reader import PdfFileReader

from app.engine import (
    EngineError,
    engine_compose,
    engine_batch,
    engine_inspect,
    engine_pipeline,
    engine_protect,
    engine_transform,
    parse_page_range,
)
from app.main import app


def _create_test_pdf(num_pages: int = 3, text_prefix: str = "Page") -> bytes:
    doc = fitz.open()
    for i in range(num_pages):
        page = doc.new_page(width=595.28, height=841.89)
        page.insert_text((50, 100), f"{text_prefix} {i+1} content")
    out = doc.tobytes()
    doc.close()
    return out


def _create_test_image(width: int = 100, height: int = 100, color: str = "red") -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


class PrismEngineTests(unittest.TestCase):
    def setUp(self):
        self.pdf1 = _create_test_pdf(3, "Doc1 Page")
        self.pdf2 = _create_test_pdf(2, "Doc2 Page")
        self.img1 = _create_test_image(200, 200, "blue")

    def test_parse_page_range(self):
        self.assertEqual(parse_page_range("1-3, 5", 5), [0, 1, 2, 4])
        self.assertEqual(parse_page_range("all", 3), [0, 1, 2])
        with self.assertRaises(EngineError):
            parse_page_range("1-10", 3)

    def test_compose_merge_and_reorder(self):
        plan = {
            "page_selection": "1-2, 5",
            "rotation": 90,
            "insert_blanks": [1],
        }
        out_bytes, mime, name = engine_compose(
            [("doc1.pdf", self.pdf1), ("doc2.pdf", self.pdf2)],
            plan,
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertEqual(doc.page_count, 4)
        self.assertEqual(doc[0].rotation, 90)
        doc.close()

    def test_compose_duplicates_and_reorders_pages_across_documents(self):
        out_bytes, mime, _ = engine_compose(
            [("doc1.pdf", self.pdf1), ("doc2.pdf", self.pdf2)],
            {"page_selection": [1, 4, 1], "rotation": {"2": 180}},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertEqual(doc.page_count, 3)
        self.assertIn("Doc1 Page 1", doc[0].get_text())
        self.assertIn("Doc2 Page 1", doc[1].get_text())
        self.assertIn("Doc1 Page 1", doc[2].get_text())
        self.assertEqual(doc[1].rotation, 180)
        doc.close()

    def test_compose_with_image(self):
        out_bytes, mime, name = engine_compose(
            [("doc1.pdf", self.pdf1), ("image.png", self.img1)],
            {},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertEqual(doc.page_count, 4)
        # Verify the image page was created as standard A4 full page
        img_page = doc[3]
        self.assertAlmostEqual(img_page.rect.width, 595.28, delta=1.0)
        self.assertAlmostEqual(img_page.rect.height, 841.89, delta=1.0)
        doc.close()

    def test_compose_generates_qr_code_stamp(self):
        output, mime, filename = engine_compose(
            [("doc1.pdf", self.pdf1)],
            {"qr_stamp": {"text": "https://example.test/receipt", "anchor": "top-right", "width_percent": 18}},
        )
        self.assertEqual((mime, filename), ("application/pdf", "composed.pdf"))
        result = fitz.open(stream=output, filetype="pdf")
        for page in result:
            image_xrefs = {image[0] for image in page.get_images(full=True)}
            self.assertTrue(image_xrefs)
        qr_image = result.extract_image(next(iter(image_xrefs)))
        self.assertEqual(qr_image["ext"], "png")
        result.close()

        response = TestClient(app).post(
            "/api/v1/compose",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"plan": json.dumps({"qr_stamp": {"text": "API QR test"}})},
        )
        self.assertEqual(response.status_code, 200)

        with self.assertRaises(EngineError):
            engine_compose([("doc1.pdf", self.pdf1)], {"qr_stamp": {"text": "   "}})
        with self.assertRaises(EngineError):
            engine_compose(
                [("doc1.pdf", self.pdf1)],
                {
                    "image_stamp": {"data": self.img1},
                    "qr_stamp": {"text": "https://example.test"},
                },
            )

    def test_compose_reverse_and_nup(self):
        out_bytes, mime, name = engine_compose(
            [("doc1.pdf", self.pdf1)],
            {"reverse": True, "nup": 2},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertEqual(doc.page_count, 2)  # 3 pages laid out 2-up -> 2 sheets
        doc.close()

    def test_compose_four_up_layout(self):
        out_bytes, mime, _ = engine_compose(
            [("doc1.pdf", self.pdf1)],
            {"nup": 4},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertEqual(doc.page_count, 1)
        self.assertAlmostEqual(doc[0].rect.width, 595.28, delta=0.1)
        self.assertAlmostEqual(doc[0].rect.height, 841.89, delta=0.1)
        text = doc[0].get_text()
        for number in range(1, 4):
            self.assertIn(f"Doc1 Page {number}", text)
        doc.close()

    def test_compose_rejects_unsupported_nup_layout(self):
        with self.assertRaises(EngineError):
            engine_compose([("doc1.pdf", self.pdf1)], {"nup": 3})

    def test_compose_watermark_and_page_numbers(self):
        out_bytes, mime, _ = engine_compose(
            [("doc1.pdf", self.pdf1)],
            {"watermark": {"text": "DRAFT"}, "page_numbers": True},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertEqual(doc.page_count, 3)
        self.assertIn("DRAFT", doc[0].get_text())
        self.assertIn("1 / 3", doc[0].get_text())
        self.assertIn("3 / 3", doc[2].get_text())
        doc.close()

    def test_compose_rejects_invalid_watermark_options(self):
        with self.assertRaises(EngineError):
            engine_compose(
                [("doc1.pdf", self.pdf1)],
                {"watermark": {"text": "DRAFT", "opacity": 2}},
            )

    def test_compose_crops_page_margins(self):
        out_bytes, mime, _ = engine_compose(
            [("doc1.pdf", self.pdf1)],
            {"crop_margins": [10, 20, 30, 40]},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertAlmostEqual(doc[0].rect.width, 555.28, delta=0.1)
        self.assertAlmostEqual(doc[0].rect.height, 781.89, delta=0.1)
        doc.close()

    def test_compose_rejects_invalid_crop_margins(self):
        for margins in ([-1, 0, 0, 0], ["bad", 0, 0, 0], [300, 0, 300, 0]):
            with self.subTest(margins=margins):
                with self.assertRaises(EngineError):
                    engine_compose([("doc1.pdf", self.pdf1)], {"crop_margins": margins})

    def test_compose_adds_template_headers_and_footers(self):
        out_bytes, mime, _ = engine_compose(
            [("doc1.pdf", self.pdf1)],
            {
                "header_text": "Report - page {page} of {pages}",
                "header_align": "center",
                "footer_text": "Internal",
                "footer_align": "right",
            },
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertIn("Report - page 1 of 3", doc[0].get_text())
        self.assertIn("Report - page 3 of 3", doc[2].get_text())
        self.assertIn("Internal", doc[1].get_text())
        doc.close()

    def test_compose_adds_custom_text_and_image_stamps(self):
        output, mime, _ = engine_compose(
            [("document.pdf", self.pdf1)],
            {
                "text_stamp": {
                    "text": "APPROVED",
                    "anchor": "top-left",
                    "font_size": 18,
                    "color": "#008800",
                },
                "image_stamp": {
                    "data": self.img1,
                    "anchor": "bottom-right",
                    "width_percent": 20,
                    "opacity": 0.7,
                },
            },
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=output, filetype="pdf")
        self.assertIn("APPROVED", doc[0].get_text())
        self.assertTrue(doc[0].get_images())
        self.assertEqual(doc.page_count, 3)
        doc.close()

    def test_compose_bates_numbers_page_background_and_border(self):
        output, mime, _ = engine_compose(
            [("document.pdf", self.pdf1)],
            {
                "bates_number": {
                    "prefix": "CASE-",
                    "suffix": "-X",
                    "start": 42,
                    "digits": 5,
                    "page_selection": "2-3",
                },
                "page_background": {"color": "#eeeeee"},
                "page_border": {"color": "#ff0000", "width": 2},
            },
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=output, filetype="pdf")
        self.assertNotIn("CASE-", doc[0].get_text())
        self.assertIn("CASE-00043-X", doc[1].get_text())
        self.assertIn("CASE-00044-X", doc[2].get_text())
        pixmap = doc[0].get_pixmap(clip=fitz.Rect(100, 200, 110, 210), alpha=False)
        self.assertEqual(pixmap.pixel(1, 1)[:3], (238, 238, 238))
        self.assertTrue(doc[0].get_drawings())
        doc.close()

    def test_compose_rejects_invalid_stamp_options(self):
        invalid_plans = (
            {"text_stamp": {"text": "Too large", "font_size": 200}},
            {"text_stamp": {"text": "Bad color", "color": "blue"}},
            {"image_stamp": {"data": b"not an image"}},
            {"image_stamp": {"data": self.img1, "anchor": "outside"}},
            {"image_stamp": {"data": self.img1, "width_percent": 90}},
            {"page_background": {"color": "white"}},
            {"page_border": {"color": "#ffffff", "width": 21}},
            {"bates_number": {"start": -1}},
            {"bates_number": {"digits": 13}},
            {"bates_number": {"page_selection": "3-1"}},
        )
        for plan in invalid_plans:
            with self.subTest(plan=plan):
                with self.assertRaises(EngineError):
                    engine_compose([("document.pdf", self.pdf1)], plan)

    def test_compose_rejects_invalid_header_alignment(self):
        with self.assertRaises(EngineError):
            engine_compose([("doc1.pdf", self.pdf1)], {"header_text": "Report", "header_align": "middle"})

    def test_transform_compress(self):
        for lvl in ["high", "medium", "lossless"]:
            comp_bytes, mime, name = engine_transform(self.pdf1, {"mode": "compress", "level": lvl})
            self.assertEqual(mime, "application/pdf")
            self.assertTrue(len(comp_bytes) > 0)

    def test_transform_grayscale(self):
        gray_bytes, mime, name = engine_transform(self.pdf1, {"mode": "grayscale", "dpi": 72})
        self.assertEqual(mime, "application/pdf")
        self.assertTrue(len(gray_bytes) > 0)

    def test_transform_extract_text_and_markdown(self):
        # Text
        text_bytes, mime, name = engine_transform(self.pdf1, {"mode": "to_text"})
        self.assertEqual(mime, "text/plain; charset=utf-8")
        self.assertIn(b"Doc1 Page 1 content", text_bytes)

        # Markdown
        md_bytes, mime, name = engine_transform(self.pdf1, {"mode": "to_markdown"})
        self.assertEqual(mime, "text/markdown; charset=utf-8")
        self.assertIn(b"# Document Text Export", md_bytes)

    def test_transform_exports_text_blocks_as_json(self):
        output, mime, filename = engine_transform(self.pdf1, {"mode": "to_json"})
        self.assertEqual((mime, filename), ("application/json", "document_text.json"))
        report = json.loads(output)
        self.assertEqual(report["page_count"], 3)
        self.assertEqual(report["pages"][0]["page"], 1)
        self.assertIn("Doc1 Page 1 content", report["pages"][0]["blocks"][0]["text"])
        self.assertEqual(len(report["pages"][0]["blocks"][0]["bbox"]), 4)

    def test_transform_exports_selectable_text_blocks_to_csv(self):
        output, mime, filename = engine_transform(self.pdf1, {"mode": "to_csv"})
        self.assertEqual((mime, filename), ("text/csv; charset=utf-8", "document_text.csv"))
        rows = list(csv.reader(io.StringIO(output.decode("utf-8-sig"))))
        self.assertEqual(rows[0], ["page", "block", "x0", "y0", "x1", "y1", "text", "block_type"])
        self.assertEqual(rows[1][0:2], ["1", "1"])
        self.assertIn("Doc1 Page 1 content", rows[1][6])
        self.assertEqual(len(rows[1]), 8)

    def test_transform_exports_printable_html_with_escaped_text(self):
        source = fitz.open()
        page = source.new_page(width=320, height=240)
        page.insert_text((32, 54), "<script>alert(1)</script>")
        pdf_bytes = source.tobytes()
        source.close()

        output, mime, filename = engine_transform(pdf_bytes, {"mode": "to_html"})
        html = output.decode("utf-8")
        self.assertEqual((mime, filename), ("text/html; charset=utf-8", "document_text.html"))
        self.assertIn('<section class="page" aria-label="Page 1"', html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_transform_exports_xml_and_rtf_text(self):
        source = fitz.open()
        page = source.new_page(width=320, height=240)
        page.insert_text((32, 54), "Café {Report}\\Final")
        pdf_bytes = source.tobytes()
        source.close()

        xml_output, xml_mime, xml_name = engine_transform(pdf_bytes, {"mode": "to_xml"})
        root = ET.fromstring(xml_output)
        self.assertEqual((xml_mime, xml_name), ("application/xml; charset=utf-8", "document_text.xml"))
        self.assertEqual(root.findtext("./page/block"), "Café {Report}\\Final")

        rtf_output, rtf_mime, rtf_name = engine_transform(pdf_bytes, {"mode": "to_rtf"})
        self.assertEqual((rtf_mime, rtf_name), ("application/rtf", "document_text.rtf"))
        self.assertIn(b"\\u233?", rtf_output)
        self.assertIn(b"\\{Report\\}", rtf_output)
        self.assertIn(b"\\\\Final", rtf_output)

    def test_transform_auto_rename_uses_a_sanitized_title(self):
        source = fitz.open(stream=self.pdf1, filetype="pdf")
        source.set_metadata({"title": "../Annual: Résumé"})
        pdf_bytes = source.tobytes()
        source.close()

        renamed, mime, filename = engine_transform(pdf_bytes, {"mode": "auto_rename"})
        self.assertEqual(mime, "application/pdf")
        self.assertEqual(renamed, pdf_bytes)
        self.assertTrue(filename.endswith(".pdf"))
        self.assertNotIn("/", filename)
        self.assertNotIn("..", filename)

    def test_transform_reports_javascript_without_executing_it(self):
        source = pikepdf.Pdf.open(io.BytesIO(self.pdf1))
        source.Root.OpenAction = pikepdf.Dictionary({
            "/S": pikepdf.Name("/JavaScript"),
            "/JS": pikepdf.String("app.alert('inspect only');"),
        })
        payload = io.BytesIO()
        source.save(payload)
        source.close()

        output, mime, filename = engine_transform(payload.getvalue(), {"mode": "show_javascript"})
        report = json.loads(output)
        self.assertEqual((mime, filename), ("application/json", "javascript_report.json"))
        self.assertEqual(report["script_count"], 1)
        self.assertFalse(report["executed"])
        self.assertEqual(report["scripts"][0]["code"], "app.alert('inspect only');")

    def test_transform_combines_pages_into_single_tall_page(self):
        output, mime, filename = engine_transform(self.pdf1, {"mode": "to_single_page"})
        self.assertEqual((mime, filename), ("application/pdf", "single_page.pdf"))
        result = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(result.page_count, 1)
        self.assertGreater(result[0].rect.height, 3 * 841)
        self.assertAlmostEqual(result[0].rect.width, 595.28, delta=0.1)
        result.close()

    def test_transform_splits_on_selectable_section_markers(self):
        source = fitz.open()
        for text in ("Introduction", "Section Alpha", "Alpha detail", "Section Beta", "Beta detail"):
            page = source.new_page(width=320, height=240)
            page.insert_text((32, 54), text)
        pdf_bytes = source.tobytes()
        source.close()

        output, mime, filename = engine_transform(
            pdf_bytes,
            {"mode": "split_by_text", "marker_text": "section"},
        )
        self.assertEqual((mime, filename), ("application/zip", "split_by_sections.zip"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            parts = archive.namelist()
            self.assertEqual(len(parts), 3)
            self.assertEqual(parts[0], "section_1_pages_1-1.pdf")
            self.assertEqual(parts[1], "section_2_pages_2-3.pdf")
            self.assertEqual(parts[2], "section_3_pages_4-5.pdf")

    def test_transform_splits_pdfs_under_a_maximum_size(self):
        source = fitz.open()
        for page_number in range(8):
            pixels = random.Random(page_number).randbytes(512 * 512 * 3)
            image = Image.frombytes("RGB", (512, 512), pixels)
            image_buffer = io.BytesIO()
            image.save(image_buffer, format="JPEG", quality=90)
            page = source.new_page(width=512, height=512)
            page.insert_image(page.rect, stream=image_buffer.getvalue())
        pdf_bytes = source.tobytes()
        source.close()

        output, mime, filename = engine_transform(
            pdf_bytes,
            {"mode": "split_by_size", "max_size_mb": 1},
        )
        self.assertEqual((mime, filename), ("application/zip", "split_by_size.zip"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertGreater(len(archive.namelist()), 1)
            total_pages = 0
            for name in archive.namelist():
                part = archive.read(name)
                self.assertLessEqual(len(part), 1024 * 1024)
                pdf_part = fitz.open(stream=part, filetype="pdf")
                total_pages += pdf_part.page_count
                pdf_part.close()
        self.assertEqual(total_pages, 8)

    def test_transform_imposes_booklet_sheets_and_pads_to_four_pages(self):
        output, mime, filename = engine_transform(self.pdf1, {"mode": "booklet"})
        self.assertEqual((mime, filename), ("application/pdf", "booklet.pdf"))
        result = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(result.page_count, 2)
        self.assertGreater(result[0].rect.width, result[0].rect.height)
        result.close()

    def test_transform_adjusts_rasterized_page_colors(self):
        output, mime, filename = engine_transform(
            self.pdf1,
            {"mode": "adjust_colors", "brightness": 1.1, "contrast": 1.2, "saturation": 0.8, "dpi": 72},
        )
        self.assertEqual((mime, filename), ("application/pdf", "color_adjusted.pdf"))
        result = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(result.page_count, 3)
        self.assertEqual(result[0].get_text().strip(), "")
        self.assertTrue(result[0].get_images())
        result.close()

    def test_transform_exports_pdf_as_cbz(self):
        cbz_bytes, mime, name = engine_transform(self.pdf1, {"mode": "to_cbz", "dpi": 72})

        self.assertEqual((mime, name), ("application/zip", "comic.cbz"))
        with zipfile.ZipFile(io.BytesIO(cbz_bytes)) as archive:
            self.assertEqual(archive.namelist(), ["page_0001.jpg", "page_0002.jpg", "page_0003.jpg"])
            with Image.open(io.BytesIO(archive.read("page_0001.jpg"))) as first_page:
                self.assertEqual(first_page.format, "JPEG")

    def test_transform_imports_cbz_images_in_natural_order(self):
        cbz_buffer = io.BytesIO()
        with zipfile.ZipFile(cbz_buffer, "w") as archive:
            archive.writestr("page10.png", _create_test_image(20, 30, "red"))
            archive.writestr("page2.png", _create_test_image(20, 30, "blue"))
            archive.writestr("01.png", _create_test_image(20, 30, "green"))

        pdf_bytes, mime, name = engine_transform(
            cbz_buffer.getvalue(), {"mode": "from_cbz", "dpi": 72}
        )

        self.assertEqual((mime, name), ("application/pdf", "comic.pdf"))
        result = fitz.open(stream=pdf_bytes, filetype="pdf")
        self.assertEqual(result.page_count, 3)
        first_pixmap = result[0].get_pixmap()
        first_image = Image.frombytes("RGB", (first_pixmap.width, first_pixmap.height), first_pixmap.samples)
        self.assertEqual(first_image.getpixel((10, 10)), (0, 128, 0))
        second_pixmap = result[1].get_pixmap()
        second_image = Image.frombytes("RGB", (second_pixmap.width, second_pixmap.height), second_pixmap.samples)
        self.assertEqual(second_image.getpixel((10, 10)), (0, 0, 255))
        result.close()

    def test_transform_rejects_invalid_cbz_archives(self):
        with self.assertRaisesRegex(EngineError, "Invalid CBZ archive"):
            engine_transform(b"not a zip file", {"mode": "from_cbz"})
        for dpi in (35, 301, 72.5, True):
            with self.subTest(dpi=dpi):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, {"mode": "to_cbz", "dpi": dpi})

    def test_cbz_conversions_have_no_fixed_page_count_ceiling(self):
        source = fitz.open()
        for _ in range(1001):
            source.new_page(width=20, height=20)
        many_page_pdf = source.tobytes()
        source.close()

        cbz_bytes, _, _ = engine_transform(many_page_pdf, {"mode": "to_cbz", "dpi": 36})
        with zipfile.ZipFile(io.BytesIO(cbz_bytes)) as archive:
            self.assertEqual(len([name for name in archive.namelist() if name.endswith(".jpg")]), 1001)

        cbz_buffer = io.BytesIO()
        image_bytes = _create_test_image(1, 1)
        with zipfile.ZipFile(cbz_buffer, "w") as archive:
            for page_number in range(1001):
                archive.writestr(f"page_{page_number + 1:04d}.png", image_bytes)
        imported_pdf, _, _ = engine_transform(cbz_buffer.getvalue(), {"mode": "from_cbz", "dpi": 72})
        result = fitz.open(stream=imported_pdf, filetype="pdf")
        self.assertEqual(result.page_count, 1001)
        result.close()

    def test_transform_overlays_matching_pdf_pages(self):
        overlay_doc = fitz.open()
        for page_number in range(3):
            page = overlay_doc.new_page(width=595.28, height=841.89)
            page.draw_rect(fitz.Rect(20, 20, 80, 80), fill=(1, 0, 0))
        overlay_bytes = overlay_doc.tobytes()
        overlay_doc.close()

        output, mime, filename = engine_transform(
            self.pdf1,
            {"mode": "overlay"},
            secondary_data=overlay_bytes,
        )
        self.assertEqual((mime, filename), ("application/pdf", "overlay.pdf"))
        result = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(result.page_count, 3)
        self.assertTrue(result[0].get_text().strip())
        base_doc = fitz.open(stream=self.pdf1, filetype="pdf")
        base_pix = base_doc[0].get_pixmap(dpi=72, alpha=False)
        result_pix = result[0].get_pixmap(dpi=72, alpha=False)
        base_image = Image.frombytes("RGB", (base_pix.width, base_pix.height), base_pix.samples)
        result_image = Image.frombytes("RGB", (result_pix.width, result_pix.height), result_pix.samples)
        self.assertGreater(sum(ImageChops.difference(base_image, result_image).convert("L").histogram()[1:]), 0)
        base_doc.close()
        result.close()

        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "overlay"})
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "overlay"}, secondary_data=self.pdf2)

    def test_inspect_reports_visual_pdf_differences(self):
        identical = engine_inspect(self.pdf1, self.pdf1)
        visual = identical["visual_comparison"]
        self.assertEqual(visual["compared_pages"], 3)
        self.assertEqual(visual["rasterized_page_differences"][0]["changed_pixel_percent"], 0)

        different = engine_inspect(self.pdf1, self.pdf2)["visual_comparison"]
        self.assertFalse(different["page_counts_match"])
        self.assertGreater(different["rasterized_page_differences"][0]["changed_pixel_percent"], 0)

    def test_transform_normalizes_existing_page_rotation(self):
        source = fitz.open(stream=self.pdf1, filetype="pdf")
        source[0].set_rotation(90)
        rotated = source.tobytes()
        source.close()

        output, mime, filename = engine_transform(rotated, {"mode": "normalize_rotation"})
        self.assertEqual((mime, filename), ("application/pdf", "rotation_normalized.pdf"))
        normalized = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(normalized[0].rotation, 0)
        self.assertGreater(normalized[0].rect.width, normalized[0].rect.height)
        self.assertIn("Doc1 Page 1 content", normalized[0].get_text())
        normalized.close()

        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "normalize_rotation"})

    def test_transform_repair_rewrites_valid_pdf_and_rejects_garbage(self):
        repaired, mime, filename = engine_transform(self.pdf1, {"mode": "repair"})
        self.assertEqual((mime, filename), ("application/pdf", "repaired.pdf"))
        repaired_doc = fitz.open(stream=repaired, filetype="pdf")
        self.assertEqual(repaired_doc.page_count, 3)
        self.assertIn("Doc1 Page 2 content", repaired_doc[1].get_text())
        repaired_doc.close()

        with self.assertRaises(EngineError):
            engine_transform(b"not a PDF file", {"mode": "repair"})

    def test_transform_splits_odd_even_and_fixed_page_groups(self):
        odd_even, mime, filename = engine_transform(self.pdf1, {"mode": "split_even_odd"})
        self.assertEqual((mime, filename), ("application/zip", "split_even_odd.zip"))
        with zipfile.ZipFile(io.BytesIO(odd_even)) as archive:
            self.assertEqual(archive.namelist(), ["odd_pages.pdf", "even_pages.pdf"])
            odd_doc = fitz.open(stream=archive.read("odd_pages.pdf"), filetype="pdf")
            even_doc = fitz.open(stream=archive.read("even_pages.pdf"), filetype="pdf")
            self.assertEqual(odd_doc.page_count, 2)
            self.assertEqual(even_doc.page_count, 1)
            self.assertIn("Doc1 Page 3 content", odd_doc[1].get_text())
            self.assertIn("Doc1 Page 2 content", even_doc[0].get_text())
            odd_doc.close()
            even_doc.close()

        grouped, mime, filename = engine_transform(
            self.pdf1,
            {"mode": "split_by_count", "pages_per_file": 2},
        )
        self.assertEqual((mime, filename), ("application/zip", "split_by_count.zip"))
        with zipfile.ZipFile(io.BytesIO(grouped)) as archive:
            self.assertEqual(archive.namelist(), ["pages_1-2.pdf", "pages_3-3.pdf"])
            page_counts = []
            for name in archive.namelist():
                part = fitz.open(stream=archive.read(name), filetype="pdf")
                page_counts.append(part.page_count)
                part.close()
            self.assertEqual(page_counts, [2, 1])

    def test_transform_split_by_count_rejects_invalid_page_counts(self):
        for value in (0, -1, 1.5, True, "many", 4):
            with self.subTest(pages_per_file=value):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, {"mode": "split_by_count", "pages_per_file": value})

    def test_transform_extracts_detected_tables_to_safe_csv_zip(self):
        table_doc = fitz.open()
        page = table_doc.new_page(width=400, height=300)
        xs = (50, 180, 310)
        ys = (80, 120, 160)
        for x in xs:
            page.draw_line((x, ys[0]), (x, ys[-1]), color=(0, 0, 0), width=1)
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y), color=(0, 0, 0), width=1)
        page.insert_text((58, 105), "Name")
        page.insert_text((188, 105), "Amount")
        page.insert_text((58, 145), "Ada")
        page.insert_text((188, 145), "=1+1")
        table_pdf = table_doc.tobytes()
        table_doc.close()

        output, mime, filename = engine_transform(table_pdf, {"mode": "extract_tables"})
        self.assertEqual((mime, filename), ("application/zip", "extracted_tables.zip"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertEqual(archive.namelist(), ["page_1_table_1.csv"])
            with archive.open(archive.namelist()[0]) as table_file:
                rows = list(csv.reader(io.TextIOWrapper(table_file, encoding="utf-8-sig")))
        self.assertEqual(rows[0], ["Name", "Amount"])
        self.assertEqual(rows[1], ["Ada", "'=1+1"])

        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "extract_tables"})

    def test_transform_removes_embedded_images_from_entire_pdf(self):
        image_doc = fitz.open()
        for _ in range(2):
            page = image_doc.new_page(width=200, height=200)
            page.insert_image(fitz.Rect(40, 40, 160, 160), stream=self.img1)
        source = image_doc.tobytes()
        image_doc.close()

        output, mime, filename = engine_transform(source, {"mode": "remove_images"})
        self.assertEqual((mime, filename), ("application/pdf", "images_removed.pdf"))
        result = fitz.open(stream=output, filetype="pdf")
        for page in result:
            pixmap = page.get_pixmap(dpi=72)
            with Image.open(io.BytesIO(pixmap.tobytes("png"))) as rendered:
                red, green, blue = rendered.convert("RGB").getpixel((100, 100))
                self.assertGreater(red, 240)
                self.assertGreater(green, 240)
                self.assertGreater(blue, 240)
        result.close()

        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "remove_images"})

    def test_transform_to_images(self):
        # Multi-page returns zip
        img_bytes, mime, name = engine_transform(self.pdf1, {"mode": "to_images", "image_format": "png"})
        self.assertEqual(mime, "application/zip")
        self.assertTrue(len(img_bytes) > 0)

        # Single page returns image directly
        single_pdf = _create_test_pdf(1, "Single")
        single_bytes, mime, name = engine_transform(single_pdf, {"mode": "to_images", "image_format": "png"})
        self.assertEqual(mime, "image/png")
        self.assertTrue(len(single_bytes) > 0)
        jpeg_bytes, mime, name = engine_transform(single_pdf, {"mode": "to_images", "image_format": "jpeg"})
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(jpeg_bytes.startswith(b"\xff\xd8"))

    def test_transform_to_images_exports_selected_page_ranges(self):
        output, mime, filename = engine_transform(
            self.pdf1,
            {"mode": "to_images", "page_selection": "3, 1", "image_format": "png", "dpi": 72},
        )
        self.assertEqual(mime, "application/zip")
        self.assertEqual(filename, "document_images.zip")
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertEqual(archive.namelist(), ["page_3.png", "page_1.png"])
            self.assertTrue(archive.read("page_3.png").startswith(b"\x89PNG"))

        one_image, mime, filename = engine_transform(
            self.pdf1,
            {"mode": "to_images", "page_selection": "2", "image_format": "jpeg", "dpi": 72},
        )
        self.assertEqual(mime, "image/jpeg")
        self.assertEqual(filename, "page_2.jpeg")
        self.assertTrue(one_image.startswith(b"\xff\xd8"))

    def test_transform_to_webp_tiff_and_svg(self):
        single_pdf = _create_test_pdf(1, "Vector")
        for fmt, expected_pil_format in (("webp", "WEBP"), ("tiff", "TIFF")):
            with self.subTest(format=fmt):
                image_bytes, mime, filename = engine_transform(
                    single_pdf,
                    {"mode": "to_images", "image_format": fmt, "dpi": 72},
                )
                self.assertEqual(mime, f"image/{fmt}")
                self.assertEqual(filename, f"page_1.{fmt}")
                with Image.open(io.BytesIO(image_bytes)) as image:
                    self.assertEqual(image.format, expected_pil_format)

        vector_bytes, mime, filename = engine_transform(
            self.pdf1,
            {"mode": "to_svg", "page_selection": "3, 1"},
        )
        self.assertEqual(mime, "application/zip")
        self.assertEqual(filename, "document_images.zip")
        with zipfile.ZipFile(io.BytesIO(vector_bytes)) as archive:
            self.assertEqual(archive.namelist(), ["page_3.svg", "page_1.svg"])
            self.assertIn(b"<svg", archive.read("page_3.svg"))

        one_svg, mime, filename = engine_transform(
            single_pdf,
            {"mode": "to_svg", "page_selection": "1"},
        )
        self.assertEqual(mime, "image/svg+xml")
        self.assertEqual(filename, "page_1.svg")
        self.assertIn(b"<svg", one_svg)

    def test_transform_to_images_rejects_invalid_format_and_dpi(self):
        for options in (
            {"mode": "to_images", "image_format": "bmp"},
            {"mode": "to_images", "dpi": 1200},
            {"mode": "to_images", "dpi": "not-a-number"},
            {"mode": "grayscale", "dpi": 0},
        ):
            with self.subTest(options=options):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, options)

    def test_transform_linearize(self):
        lin_bytes, mime, name = engine_transform(self.pdf1, {"mode": "linearize"})
        self.assertEqual(mime, "application/pdf")
        self.assertTrue(len(lin_bytes) > 0)

    def test_transform_metadata_updates_selected_fields(self):
        doc = fitz.open(stream=self.pdf1, filetype="pdf")
        doc.set_metadata({"title": "Original title", "author": "Original author"})
        source = doc.tobytes()
        doc.close()

        updated, mime, _ = engine_transform(
            source,
            {"mode": "metadata", "title": "Release copy", "subject": "Quarterly report"},
        )
        self.assertEqual(mime, "application/pdf")
        result = fitz.open(stream=updated, filetype="pdf")
        self.assertEqual(result.metadata["title"], "Release copy")
        self.assertEqual(result.metadata["author"], "Original author")
        self.assertEqual(result.metadata["subject"], "Quarterly report")
        self.assertEqual(result.page_count, 3)
        result.close()

    def test_transform_metadata_requires_nonempty_update(self):
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "metadata"})
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "metadata", "title": "x" * 513})

    def test_transform_extract_pages(self):
        output, mime, _ = engine_transform(
            self.pdf1,
            {"mode": "extract_pages", "page_selection": "3, 1-2"},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(doc.page_count, 3)
        self.assertIn("Doc1 Page 3", doc[0].get_text())
        self.assertIn("Doc1 Page 1", doc[1].get_text())
        doc.close()

    def test_transform_split_pages_creates_one_pdf_per_page(self):
        output, mime, _ = engine_transform(self.pdf1, {"mode": "split_pages"})
        self.assertEqual(mime, "application/zip")
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertEqual(archive.namelist(), ["page_1.pdf", "page_2.pdf", "page_3.pdf"])
            page = fitz.open(stream=archive.read("page_2.pdf"), filetype="pdf")
            self.assertEqual(page.page_count, 1)
            self.assertIn("Doc1 Page 2", page[0].get_text())
            page.close()

    def test_transform_extract_pages_rejects_out_of_range(self):
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "extract_pages", "page_selection": "1-4"})

    def test_transform_adds_nested_bookmarks(self):
        output, mime, _ = engine_transform(
            self.pdf1,
            {"mode": "bookmarks", "bookmarks": [
                {"title": "Introduction", "page": 1},
                {"title": "Overview", "page": 2},
                {"title": "Details", "page": 3, "level": 2},
            ]},
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(doc.get_toc(), [
            [1, "Introduction", 1],
            [1, "Overview", 2],
            [2, "Details", 3],
        ])
        doc.close()

    def test_transform_removes_existing_bookmarks(self):
        bookmarked, _, _ = engine_transform(
            self.pdf1,
            {"mode": "bookmarks", "bookmarks": [{"title": "Chapter", "page": 1}]},
        )
        removed, mime, filename = engine_transform(bookmarked, {"mode": "remove_bookmarks"})
        self.assertEqual((mime, filename), ("application/pdf", "bookmarks_removed.pdf"))
        doc = fitz.open(stream=removed, filetype="pdf")
        self.assertEqual(doc.get_toc(), [])
        doc.close()
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "remove_bookmarks"})

    def test_transform_adds_text_annotation_variants(self):
        annotation_types = {
            "highlight": "Highlight",
            "underline": "Underline",
            "strikeout": "StrikeOut",
            "note": "Text",
        }
        for annotation_type, expected_type in annotation_types.items():
            with self.subTest(annotation_type=annotation_type):
                options = {
                    "mode": "annotate",
                    "annotation_type": annotation_type,
                    "search_terms": ["Page 1"],
                    "note_text": "Review this passage" if annotation_type == "note" else "",
                }
                output, mime, filename = engine_transform(self.pdf1, options)
                self.assertEqual(mime, "application/pdf")
                self.assertEqual(filename, "annotated.pdf")
                doc = fitz.open(stream=output, filetype="pdf")
                page = doc[0]
                annotations = list(page.annots())
                self.assertEqual(len(annotations), 1)
                self.assertEqual(annotations[0].type[1], expected_type)
                if annotation_type == "note":
                    self.assertEqual(annotations[0].info["content"], "Review this passage")
                doc.close()

    def test_transform_annotations_reject_invalid_or_unmatched_terms(self):
        invalid_options = (
            {"mode": "annotate", "annotation_type": "popup", "search_terms": ["Page 1"]},
            {"mode": "annotate", "annotation_type": "highlight", "search_terms": []},
            {"mode": "annotate", "annotation_type": "note", "search_terms": ["Page 1"]},
            {"mode": "annotate", "annotation_type": "highlight", "search_terms": ["missing phrase"]},
        )
        for options in invalid_options:
            with self.subTest(options=options):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, options)

    def test_transform_fill_and_flatten_text_form_fields(self):
        source_doc = fitz.open()
        source_page = source_doc.new_page()
        source_page.insert_text((50, 50), "Application")
        widget = fitz.Widget()
        widget.field_name = "Applicant"
        widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        widget.rect = fitz.Rect(50, 80, 260, 110)
        widget.field_value = ""
        source_page.add_widget(widget)
        source = source_doc.tobytes()
        source_doc.close()

        filled, mime, filename = engine_transform(
            source,
            {"mode": "fill_form", "fields": {"Applicant": "Ada Lovelace"}},
        )
        self.assertEqual((mime, filename), ("application/pdf", "form_filled.pdf"))
        filled_doc = fitz.open(stream=filled, filetype="pdf")
        form_page = filled_doc[0]
        filled_widgets = list(form_page.widgets())
        self.assertEqual(len(filled_widgets), 1)
        self.assertEqual(filled_widgets[0].field_value, "Ada Lovelace")
        filled_doc.close()

        flattened, mime, filename = engine_transform(filled, {"mode": "flatten_forms"})
        self.assertEqual((mime, filename), ("application/pdf", "form_flattened.pdf"))
        flat_doc = fitz.open(stream=flattened, filetype="pdf")
        flat_page = flat_doc[0]
        self.assertEqual(list(flat_page.widgets() or ()), [])
        self.assertIn("Ada Lovelace", flat_page.get_text())
        flat_doc.close()

    def test_transform_form_operations_reject_unknown_fields_and_empty_forms(self):
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "fill_form", "fields": {"Missing": "value"}})
        with self.assertRaises(EngineError):
            engine_transform(self.pdf1, {"mode": "flatten_forms"})

    def test_transform_delete_rotate_resize_and_insert_blank_pages(self):
        deleted, mime, _ = engine_transform(
            self.pdf1, {"mode": "delete_pages", "page_selection": "2"}
        )
        self.assertEqual(mime, "application/pdf")
        deleted_doc = fitz.open(stream=deleted, filetype="pdf")
        self.assertEqual(deleted_doc.page_count, 2)
        self.assertIn("Doc1 Page 3", deleted_doc[1].get_text())
        deleted_doc.close()

        rotated, _, _ = engine_transform(
            self.pdf1, {"mode": "rotate_pages", "page_selection": "2-3", "angle": 180}
        )
        rotated_doc = fitz.open(stream=rotated, filetype="pdf")
        self.assertEqual([page.rotation for page in rotated_doc], [0, 180, 180])
        rotated_doc.close()

        resized, _, filename = engine_transform(
            self.pdf1, {"mode": "resize_pages", "page_size": "letter"}
        )
        self.assertEqual(filename, "resized_letter.pdf")
        resized_doc = fitz.open(stream=resized, filetype="pdf")
        self.assertAlmostEqual(resized_doc[0].rect.width, 612, delta=0.1)
        self.assertAlmostEqual(resized_doc[0].rect.height, 792, delta=0.1)
        resized_doc.close()

        inserted, _, _ = engine_transform(
            self.pdf1, {"mode": "insert_blank_pages", "after_pages": [0, 2]}
        )
        inserted_doc = fitz.open(stream=inserted, filetype="pdf")
        self.assertEqual(inserted_doc.page_count, 5)
        self.assertEqual(inserted_doc[0].get_text().strip(), "")
        self.assertIn("Doc1 Page 1", inserted_doc[1].get_text())
        self.assertEqual(inserted_doc[3].get_text().strip(), "")
        inserted_doc.close()

    def test_transform_page_operations_reject_unsafe_invalid_input(self):
        invalid_options = (
            {"mode": "delete_pages", "page_selection": ""},
            {"mode": "delete_pages", "page_selection": "1-3"},
            {"mode": "rotate_pages", "page_selection": "1", "angle": 45},
            {"mode": "resize_pages", "page_size": "tabloid"},
            {"mode": "insert_blank_pages", "after_pages": [4]},
        )
        for options in invalid_options:
            with self.subTest(options=options):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, options)

    def test_transform_extract_and_remove_attachments(self):
        source_doc = fitz.open(stream=self.pdf1, filetype="pdf")
        source_doc.embfile_add("report.txt", b"private report")
        source_doc.embfile_add("folder/report.txt", b"second report")
        source = source_doc.tobytes()
        source_doc.close()

        extracted, mime, _ = engine_transform(source, {"mode": "extract_attachments"})
        self.assertEqual(mime, "application/zip")
        with zipfile.ZipFile(io.BytesIO(extracted)) as archive:
            self.assertEqual(set(archive.namelist()), {"report.txt", "report_2.txt"})
            self.assertEqual(archive.read("report.txt"), b"private report")
            self.assertEqual(archive.read("report_2.txt"), b"second report")

        cleaned, _, _ = engine_transform(source, {"mode": "remove_attachments"})
        clean_doc = fitz.open(stream=cleaned, filetype="pdf")
        self.assertEqual(clean_doc.embfile_names(), [])
        clean_doc.close()

    def test_transform_add_attachment_and_remove_links(self):
        attached, mime, _ = engine_transform(
            self.pdf1,
            {"mode": "add_attachment", "attachment_name": "notes.txt", "attachment_data": b"private note"},
        )
        self.assertEqual(mime, "application/pdf")
        attached_doc = fitz.open(stream=attached, filetype="pdf")
        self.assertEqual(attached_doc.embfile_names(), ["notes.txt"])
        self.assertEqual(attached_doc.embfile_get("notes.txt"), b"private note")
        attached_doc.close()

        source = fitz.open(stream=self.pdf1, filetype="pdf")
        source[0].insert_link({
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(50, 80, 120, 110),
            "uri": "https://example.test/remove-me",
        })
        linked_pdf = source.tobytes()
        source.close()
        cleaned, _, _ = engine_transform(linked_pdf, {"mode": "remove_links"})
        clean_doc = fitz.open(stream=cleaned, filetype="pdf")
        self.assertEqual(clean_doc[0].get_links(), [])
        clean_doc.close()

    def test_transform_adds_links_and_exports_annotation_data(self):
        output, mime, _ = engine_transform(
            self.pdf1,
            {"mode": "add_links", "links": [{
                "page": 2,
                "uri": "https://example.test/report",
                "rect": [50, 80, 180, 110],
            }]},
        )
        self.assertEqual(mime, "application/pdf")
        linked_doc = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(linked_doc[1].get_links()[0]["uri"], "https://example.test/report")
        linked_doc.close()

        annotated, _, _ = engine_transform(
            self.pdf1,
            {"mode": "annotate", "annotation_type": "note", "search_terms": ["Page 1"], "note_text": "Check"},
        )
        report, mime, filename = engine_transform(annotated, {"mode": "export_annotations"})
        self.assertEqual((mime, filename), ("application/json", "annotations.json"))
        annotations = json.loads(report)
        self.assertEqual(len(annotations), 1)
        self.assertEqual(annotations[0]["page"], 1)
        self.assertEqual(annotations[0]["content"], "Check")

    def test_transform_add_links_reject_invalid_targets(self):
        invalid_links = (
            [{"page": 0, "uri": "https://example.com", "rect": [1, 1, 2, 2]}],
            [{"page": 1.5, "uri": "https://example.com", "rect": [1, 1, 2, 2]}],
            [{"page": True, "uri": "https://example.com", "rect": [1, 1, 2, 2]}],
            [{"page": 1, "uri": "javascript:alert(1)", "rect": [1, 1, 2, 2]}],
            [{"page": 1, "uri": "mailto:", "rect": [1, 1, 2, 2]}],
            [{"page": 1, "uri": "http://[invalid", "rect": [1, 1, 2, 2]}],
            [{"page": 1, "uri": "https://example.com", "rect": [1, 1, 900, 2]}],
            [{"page": 1, "uri": "https://example.com", "rect": [2, 2, 1, 1]}],
        )
        for links in invalid_links:
            with self.subTest(links=links):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, {"mode": "add_links", "links": links})

    def test_new_export_and_link_operations_are_available_via_api(self):
        client = TestClient(app)
        capabilities = client.get("/api/engine/capabilities")
        self.assertEqual(capabilities.status_code, 200)
        capability_ids = {item["id"] for item in capabilities.json()}
        self.assertTrue({
            "to-json", "add-links", "export-annotations", "to-svg",
            "split-even-odd", "split-by-count", "extract-tables", "to-csv", "to-html", "normalize-rotation", "repair", "remove-images",
            "to-xml", "to-rtf", "adjust-colors", "overlay", "booklet", "to-single-page",
            "qr-stamp", "split-by-size", "split-by-text", "auto-rename", "validate-signatures", "show-javascript",
        } <= capability_ids)

        exported = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "to_json"})},
        )
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported.headers["content-type"], "application/json")
        self.assertEqual(json.loads(exported.content)["page_count"], 3)

        csv_export = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "to_csv"})},
        )
        self.assertEqual(csv_export.status_code, 200)
        self.assertTrue(csv_export.headers["content-type"].startswith("text/csv"))
        self.assertIn(b"Doc1 Page 1 content", csv_export.content)

        html_export = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "to_html"})},
        )
        self.assertEqual(html_export.status_code, 200)
        self.assertTrue(html_export.headers["content-type"].startswith("text/html"))
        self.assertIn(b"Doc1 Page 1 content", html_export.content)

        overlay_export = client.post(
            "/api/v1/transform",
            files=[
                ("files", ("base.pdf", self.pdf1, "application/pdf")),
                ("files", ("overlay.pdf", self.pdf1, "application/pdf")),
            ],
            data={"options": json.dumps({"mode": "overlay"})},
        )
        self.assertEqual(overlay_export.status_code, 200)
        self.assertTrue(overlay_export.headers["content-type"].startswith("application/pdf"))

        linked = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "add_links", "links": [{
                "page": 1,
                "uri": "https://example.test/api",
                "rect": [50, 80, 180, 110],
            }]})},
        )
        self.assertEqual(linked.status_code, 200)
        linked_doc = fitz.open(stream=linked.content, filetype="pdf")
        self.assertEqual(linked_doc[0].get_links()[0]["uri"], "https://example.test/api")
        linked_doc.close()

        split = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "split_by_count", "pages_per_file": 2})},
        )
        self.assertEqual(split.status_code, 200)
        self.assertEqual(split.headers["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(split.content)) as archive:
            self.assertEqual(archive.namelist(), ["pages_1-2.pdf", "pages_3-3.pdf"])

        odd_even = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "split_even_odd"})},
        )
        self.assertEqual(odd_even.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(odd_even.content)) as archive:
            self.assertEqual(archive.namelist(), ["odd_pages.pdf", "even_pages.pdf"])

    def test_transform_replaces_or_removes_searchable_text(self):
        replaced, mime, _ = engine_transform(
            self.pdf1,
            {"mode": "replace_text", "search_terms": ["Page"], "replacement_text": "Sheet"},
        )
        self.assertEqual(mime, "application/pdf")
        replaced_doc = fitz.open(stream=replaced, filetype="pdf")
        for page in replaced_doc:
            page_text = page.get_text()
            self.assertIn("Sheet", page_text)
            self.assertNotIn("Page", page_text)
        replaced_doc.close()

        removed, _, _ = engine_transform(
            self.pdf1,
            {"mode": "replace_text", "search_terms": ["content"], "replacement_text": ""},
        )
        removed_doc = fitz.open(stream=removed, filetype="pdf")
        self.assertNotIn("content", "".join(page.get_text() for page in removed_doc))
        removed_doc.close()

    def test_transform_replace_text_rejects_missing_or_invalid_terms(self):
        invalid_options = (
            {"mode": "replace_text", "search_terms": []},
            {"mode": "replace_text", "search_terms": ["absent"]},
            {"mode": "replace_text", "search_terms": ["Page"], "replacement_text": "x" * 201},
        )
        for options in invalid_options:
            with self.subTest(options=options):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, options)

    def test_transform_extract_images_and_remove_or_flatten_annotations(self):
        image_doc = fitz.open()
        image_page = image_doc.new_page()
        image_page.insert_image(fitz.Rect(20, 20, 120, 120), stream=self.img1)
        image_pdf = image_doc.tobytes()
        image_doc.close()
        extracted_images, mime, _ = engine_transform(image_pdf, {"mode": "extract_images"})
        self.assertEqual(mime, "application/zip")
        with zipfile.ZipFile(io.BytesIO(extracted_images)) as archive:
            self.assertEqual(len(archive.namelist()), 1)
            self.assertGreater(len(archive.read(archive.namelist()[0])), 0)

        annotated, _, _ = engine_transform(
            self.pdf1, {"mode": "annotate", "search_terms": ["Page 1"]}
        )
        flattened, _, _ = engine_transform(annotated, {"mode": "flatten_annotations"})
        flat_doc = fitz.open(stream=flattened, filetype="pdf")
        flat_page = flat_doc[0]
        self.assertEqual(list(flat_page.annots() or ()), [])
        flat_doc.close()

        removed, _, _ = engine_transform(annotated, {"mode": "remove_annotations"})
        removed_doc = fitz.open(stream=removed, filetype="pdf")
        removed_page = removed_doc[0]
        self.assertEqual(list(removed_page.annots() or ()), [])
        removed_doc.close()

    def test_transform_split_custom_ranges_reverse_and_blank_page_cleanup(self):
        output, mime, _ = engine_transform(
            self.pdf1, {"mode": "split_ranges", "ranges": ["1-2", "3, 1"]}
        )
        self.assertEqual(mime, "application/zip")
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            self.assertEqual(archive.namelist(), ["range_1.pdf", "range_2.pdf"])
            second_range = fitz.open(stream=archive.read("range_2.pdf"), filetype="pdf")
            self.assertIn("Doc1 Page 3", second_range[0].get_text())
            self.assertIn("Doc1 Page 1", second_range[1].get_text())
            second_range.close()

        reversed_pdf, _, _ = engine_transform(self.pdf1, {"mode": "reverse_pages"})
        reversed_doc = fitz.open(stream=reversed_pdf, filetype="pdf")
        self.assertIn("Doc1 Page 3", reversed_doc[0].get_text())
        self.assertIn("Doc1 Page 1", reversed_doc[2].get_text())
        reversed_doc.close()

        source = fitz.open()
        source.new_page()
        content_page = source.new_page()
        content_page.insert_text((100, 100), "Content only")
        source.new_page()
        source_pdf = source.tobytes()
        source.close()
        cleaned, _, _ = engine_transform(source_pdf, {"mode": "remove_blank_pages"})
        clean_doc = fitz.open(stream=cleaned, filetype="pdf")
        self.assertEqual(clean_doc.page_count, 1)
        self.assertIn("Content only", clean_doc[0].get_text())
        clean_doc.close()

    def test_transform_crop_to_content_and_page_labels(self):
        cropped, _, _ = engine_transform(
            self.pdf1, {"mode": "crop_to_content", "margin": 12}
        )
        cropped_doc = fitz.open(stream=cropped, filetype="pdf")
        self.assertLess(cropped_doc[0].rect.width, 595.28)
        self.assertLess(cropped_doc[0].rect.height, 841.89)
        cropped_doc.close()

        labeled, _, _ = engine_transform(
            self.pdf1,
            {"mode": "add_page_labels", "label_style": "R", "label_prefix": "Part-", "first_page_number": 3},
        )
        labeled_doc = fitz.open(stream=labeled, filetype="pdf")
        self.assertEqual(labeled_doc.get_page_labels()[0]["prefix"], "Part-")
        self.assertEqual(labeled_doc.get_page_labels()[0]["style"], "R")
        cleared, _, _ = engine_transform(labeled, {"mode": "clear_page_labels"})
        cleared_doc = fitz.open(stream=cleared, filetype="pdf")
        self.assertEqual(cleared_doc.get_page_labels(), [])
        cleared_doc.close()
        labeled_doc.close()

    def test_transform_export_links_and_embedded_fonts(self):
        source = fitz.open(stream=self.pdf1, filetype="pdf")
        source[0].insert_link({
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(50, 80, 120, 110),
            "uri": "https://example.test/document",
        })
        linked_pdf = source.tobytes()
        source.close()
        links, mime, _ = engine_transform(linked_pdf, {"mode": "extract_links"})
        self.assertEqual(mime, "application/json")
        link_records = json.loads(links)
        self.assertEqual(link_records[0]["uri"], "https://example.test/document")
        self.assertEqual(link_records[0]["page"], 1)
        font_doc = fitz.open()
        font_page = font_doc.new_page()
        font = fitz.Font("tiro")
        font_page.insert_font(fontname="EmbeddedTestFont", fontbuffer=font.buffer)
        font_page.insert_text((50, 80), "Embedded font extraction", fontname="EmbeddedTestFont")
        font_pdf = font_doc.tobytes()
        font_doc.close()
        extracted_fonts, font_mime, _ = engine_transform(font_pdf, {"mode": "extract_fonts"})
        self.assertEqual(font_mime, "application/zip")
        with zipfile.ZipFile(io.BytesIO(extracted_fonts)) as archive:
            self.assertEqual(len(archive.namelist()), 1)
            self.assertTrue(archive.namelist()[0].endswith(".cid"))
            self.assertGreater(len(archive.read(archive.namelist()[0])), 0)

    def test_transform_annotation_and_form_operations_via_api(self):
        client = TestClient(app)
        annotated = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({
                "mode": "annotate",
                "annotation_type": "highlight",
                "search_terms": ["Page 2"],
            })},
        )
        self.assertEqual(annotated.status_code, 200)
        annotated_doc = fitz.open(stream=annotated.content, filetype="pdf")
        annotated_page = annotated_doc[1]
        self.assertEqual(len(list(annotated_page.annots())), 1)
        annotated_doc.close()

        source_doc = fitz.open()
        source_page = source_doc.new_page()
        widget = fitz.Widget()
        widget.field_name = "Applicant"
        widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        widget.rect = fitz.Rect(50, 80, 260, 110)
        widget.field_value = ""
        source_page.add_widget(widget)
        form_pdf = source_doc.tobytes()
        source_doc.close()
        filled = client.post(
            "/api/v1/transform",
            files={"files": ("form.pdf", form_pdf, "application/pdf")},
            data={"options": json.dumps({"mode": "fill_form", "fields": {"Applicant": "Ada"}})},
        )
        self.assertEqual(filled.status_code, 200)
        filled_doc = fitz.open(stream=filled.content, filetype="pdf")
        filled_page = filled_doc[0]
        self.assertEqual(list(filled_page.widgets())[0].field_value, "Ada")
        filled_doc.close()

    def test_transform_page_organization_and_range_split_via_api(self):
        client = TestClient(app)
        deleted = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "delete_pages", "page_selection": "2"})},
        )
        self.assertEqual(deleted.status_code, 200)
        deleted_doc = fitz.open(stream=deleted.content, filetype="pdf")
        self.assertEqual(deleted_doc.page_count, 2)
        deleted_doc.close()

        split = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "split_ranges", "ranges": ["1", "2-3"]})},
        )
        self.assertEqual(split.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(split.content)) as archive:
            self.assertEqual(archive.namelist(), ["range_1.pdf", "range_2.pdf"])

    def test_compose_image_stamp_via_api(self):
        client = TestClient(app)
        response = client.post(
            "/api/v1/compose",
            files=[
                ("files", ("input.pdf", self.pdf1, "application/pdf")),
                ("stamp_image", ("stamp.png", self.img1, "image/png")),
            ],
            data={"plan": json.dumps({"image_stamp": {"anchor": "center", "width_percent": 15}})},
        )
        self.assertEqual(response.status_code, 200)
        doc = fitz.open(stream=response.content, filetype="pdf")
        self.assertTrue(doc[0].get_images())
        doc.close()

    def test_compose_bates_number_and_background_via_api(self):
        client = TestClient(app)
        response = client.post(
            "/api/v1/compose",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"plan": json.dumps({
                "bates_number": {
                    "prefix": "CASE-",
                    "start": 7,
                    "digits": 4,
                    "page_selection": "2",
                },
                "page_background": {"color": "#eeeeee"},
                "page_border": {"color": "#00aa00", "width": 1.5},
            })},
        )
        self.assertEqual(response.status_code, 200)
        doc = fitz.open(stream=response.content, filetype="pdf")
        self.assertNotIn("CASE-", doc[0].get_text())
        self.assertIn("CASE-0008", doc[1].get_text())
        pixmap = doc[0].get_pixmap(clip=fitz.Rect(100, 200, 110, 210), alpha=False)
        self.assertEqual(pixmap.pixel(1, 1)[:3], (238, 238, 238))
        doc.close()

    def test_transform_text_replacement_and_attachment_via_api(self):
        client = TestClient(app)
        response = client.post(
            "/api/v1/transform",
            files=[
                ("files", ("input.pdf", self.pdf1, "application/pdf")),
                ("attachment", ("notes.txt", b"api attachment", "text/plain")),
            ],
            data={"options": json.dumps({"mode": "add_attachment"})},
        )
        self.assertEqual(response.status_code, 200)
        attached_doc = fitz.open(stream=response.content, filetype="pdf")
        self.assertIn("notes.txt", attached_doc.embfile_names())
        attached_doc.close()

        replaced = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({
                "mode": "replace_text",
                "search_terms": ["Page 1"],
                "replacement_text": "Section One",
            })},
        )
        self.assertEqual(replaced.status_code, 200)
        replaced_doc = fitz.open(stream=replaced.content, filetype="pdf")
        self.assertIn("Section One", replaced_doc[0].get_text())
        self.assertNotIn("Page 1", replaced_doc[0].get_text())
        replaced_doc.close()

    def test_transform_selected_page_image_export_via_api(self):
        client = TestClient(app)
        response = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({
                "mode": "to_images",
                "page_selection": "2",
                "image_format": "png",
                "dpi": 72,
            })},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="page_2.png"')
        self.assertTrue(response.content.startswith(b"\x89PNG"))

        vector = client.post(
            "/api/v1/transform",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={"options": json.dumps({"mode": "to_svg", "page_selection": "1"})},
        )
        self.assertEqual(vector.status_code, 200)
        self.assertEqual(vector.headers["content-type"], "image/svg+xml")
        self.assertTrue(vector.content.lstrip().startswith(b"<svg"))
    def test_transform_bookmarks_rejects_invalid_page_or_level(self):
        invalid_sets = (
            [{"title": "Out of range", "page": 4}],
            [{"title": "Invalid depth", "page": 1, "level": 4}],
            [{"title": "", "page": 1}],
        )
        for entries in invalid_sets:
            with self.subTest(entries=entries):
                with self.assertRaises(EngineError):
                    engine_transform(self.pdf1, {"mode": "bookmarks", "bookmarks": entries})

    def test_protect_encrypt_and_decrypt(self):
        enc_bytes, mime, name = engine_protect(self.pdf1, {"mode": "encrypt", "password": "password123"})
        self.assertEqual(mime, "application/pdf")

        # Verify password is required
        doc = fitz.open(stream=enc_bytes, filetype="pdf")
        self.assertTrue(doc.is_encrypted)
        self.assertTrue(doc.authenticate("password123"))
        doc.close()

        # Decrypt
        dec_bytes, mime, name = engine_protect(enc_bytes, {"mode": "decrypt", "password": "password123"})
        doc2 = fitz.open(stream=dec_bytes, filetype="pdf")
        self.assertFalse(doc2.is_encrypted)
        doc2.close()

    def test_protect_sanitize(self):
        doc = fitz.open(stream=self.pdf1, filetype="pdf")
        doc.set_metadata({"title": "Private title", "author": "Private author"})
        doc.set_xml_metadata(
            "<x:xmpmeta xmlns:x='adobe:ns:meta/'><rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>"
            "<rdf:Description rdf:about=''/></rdf:RDF></x:xmpmeta>"
        )
        doc.embfile_add("private.txt", b"confidential attachment")
        page = doc[0]
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(50, 150, 100, 170), "uri": "https://example.com"})
        page.add_text_annot((100, 200), "private annotation")
        source = doc.tobytes()
        doc.close()

        with pikepdf.open(io.BytesIO(source)) as pdf:
            pdf.Root["/OpenAction"] = pikepdf.Dictionary({
                "/S": pikepdf.Name("/JavaScript"),
                "/JS": pikepdf.String("app.alert('private script')"),
            })
            pdf.Root["/Names"] = pikepdf.Dictionary({
                "/JavaScript": pikepdf.Dictionary({
                    "/Names": pikepdf.Array([
                        pikepdf.String("private script"),
                        pikepdf.Dictionary({
                            "/S": pikepdf.Name("/JavaScript"),
                            "/JS": pikepdf.String("app.alert('named script')"),
                        }),
                    ]),
                }),
            })
            pdf.Root["/AcroForm"] = pikepdf.Dictionary({
                "/Fields": pikepdf.Array([
                    pikepdf.Dictionary({
                        "/T": pikepdf.String("field"),
                        "/AA": pikepdf.Dictionary({
                            "/K": pikepdf.Dictionary({
                                "/S": pikepdf.Name("/JavaScript"),
                                "/JS": pikepdf.String("app.alert('field script')"),
                            }),
                        }),
                    }),
                ]),
                "/XFA": pikepdf.String("private form script"),
            })
            unsafe = io.BytesIO()
            pdf.save(unsafe)

        san_bytes, mime, name = engine_protect(unsafe.getvalue(), {"mode": "sanitize"})
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=san_bytes, filetype="pdf")
        self.assertEqual(doc.metadata.get("title", ""), "")
        self.assertEqual(doc.metadata.get("author", ""), "")
        self.assertEqual(doc.get_xml_metadata(), "")
        self.assertEqual(doc.embfile_names(), [])
        self.assertEqual(doc[0].get_links(), [])
        self.assertIsNone(doc[0].first_annot)
        doc.close()

        with pikepdf.open(io.BytesIO(san_bytes)) as clean:
            self.assertNotIn("/OpenAction", clean.Root)
            self.assertNotIn("/AA", clean.Root)
            self.assertNotIn("/Metadata", clean.Root)
            self.assertNotIn("/Names", clean.Root)
            self.assertNotIn("/XFA", clean.Root["/AcroForm"])
            self.assertNotIn("/AA", clean.Root["/AcroForm"]["/Fields"][0])
            for page in clean.pages:
                self.assertNotIn("/AA", page.obj)
                self.assertNotIn("/Annots", page.obj)

    def test_protect_redact(self):
        red_bytes, mime, name = engine_protect(self.pdf1, {"mode": "redact", "redact_terms": ["Doc1 Page 1"]})
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=red_bytes, filetype="pdf")
        text = doc[0].get_text()
        self.assertNotIn("Doc1 Page 1", text)
        doc.close()

    def test_protect_redact_rejects_empty_or_nontext_terms(self):
        for terms in (["  "], [12], []):
            with self.subTest(terms=terms):
                with self.assertRaises(EngineError):
                    engine_protect(self.pdf1, {"mode": "redact", "redact_terms": terms})

    def test_protect_regex_redact_removes_matching_selectable_text(self):
        red_bytes, mime, name = engine_protect(
            self.pdf1,
            {"mode": "regex_redact", "regex_patterns": [r"Doc\d\s+Page\s+1"]},
        )
        self.assertEqual((mime, name), ("application/pdf", "regex_redacted.pdf"))
        result = fitz.open(stream=red_bytes, filetype="pdf")
        self.assertNotIn("Doc1 Page 1", result[0].get_text())
        result.close()

    def test_protect_regex_redact_rejects_invalid_or_unmatched_patterns(self):
        for patterns in ([], ["("], ["missing text"]):
            with self.subTest(patterns=patterns):
                with self.assertRaises(EngineError):
                    engine_protect(self.pdf1, {"mode": "regex_redact", "regex_patterns": patterns})

    def test_protect_manual_redact_removes_content_in_page_region(self):
        source = fitz.open(stream=self.pdf1, filetype="pdf")
        rect = source[0].search_for("Doc1 Page 1")[0]
        source.close()
        redactions = [{"page": 1, "rect": [rect.x0, rect.y0, rect.x1, rect.y1]}]

        red_bytes, mime, name = engine_protect(
            self.pdf1, {"mode": "manual_redact", "redactions": redactions}
        )

        self.assertEqual((mime, name), ("application/pdf", "manual_redacted.pdf"))
        result = fitz.open(stream=red_bytes, filetype="pdf")
        self.assertNotIn("Doc1 Page 1", result[0].get_text())
        result.close()

    def test_protect_manual_redact_rejects_invalid_regions(self):
        invalid_redactions = (
            [{"page": 0, "rect": [1, 1, 10, 10]}],
            [{"page": 1, "rect": [1, 1, float("inf"), 10]}],
            [{"page": 1, "rect": [-1, 1, 10, 10]}],
            [{"page": 1, "rect": [5, 5, 5, 10]}],
            [{"page": 1, "rect": [True, 1, 10, 10]}],
            [{"page": 1, "rect": ["1", 1, 10, 10]}],
        )
        for redactions in invalid_redactions:
            with self.subTest(redactions=redactions):
                with self.assertRaises(EngineError):
                    engine_protect(self.pdf1, {"mode": "manual_redact", "redactions": redactions})

    def test_protect_manual_redact_via_api(self):
        source = fitz.open(stream=self.pdf1, filetype="pdf")
        rect = source[0].search_for("Doc1 Page 1")[0]
        source.close()
        client = TestClient(app)
        response = client.post(
            "/api/v1/protect",
            files={"files": ("input.pdf", self.pdf1, "application/pdf")},
            data={
                "options": json.dumps({
                    "mode": "manual_redact",
                    "redactions": [{"page": 1, "rect": [rect.x0, rect.y0, rect.x1, rect.y1]}],
                })
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("manual_redacted.pdf", response.headers["content-disposition"])
        result = fitz.open(stream=response.content, filetype="pdf")
        self.assertNotIn("Doc1 Page 1", result[0].get_text())
        result.close()

    def test_protect_sign_requires_certificate(self):
        with self.assertRaisesRegex(EngineError, "requires a PKCS#12"):
            engine_protect(self.pdf1, {"mode": "sign", "cert_password": "secret"})

    def test_protect_signs_pdf_with_pkcs12_certificate(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Prism test signer")])
        now = datetime.now(timezone.utc)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(private_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .sign(private_key, hashes.SHA256())
        )
        p12_data = serialization.pkcs12.serialize_key_and_certificates(
            b"test signer",
            private_key,
            certificate,
            None,
            serialization.BestAvailableEncryption(b"test-password"),
        )
        signed, mime, _ = engine_protect(
            self.pdf1,
            {"mode": "sign", "cert_password": "test-password"},
            p12_data,
        )
        self.assertEqual(mime, "application/pdf")
        reader = PdfFileReader(io.BytesIO(signed))
        self.assertEqual(len(reader.embedded_signatures), 1)
        validation, validation_mime, validation_name = engine_transform(
            signed,
            {"mode": "validate_signatures"},
        )
        report = json.loads(validation)
        self.assertEqual((validation_mime, validation_name), ("application/json", "signature_validation.json"))
        self.assertEqual(report["signature_count"], 1)
        self.assertTrue(report["signatures"][0]["cryptographic_integrity_valid"])
        self.assertIn("certificate_trusted", report["signatures"][0])

        unsigned, _, _ = engine_transform(self.pdf1, {"mode": "validate_signatures"})
        self.assertEqual(json.loads(unsigned)["signature_count"], 0)

    def test_inspect_and_diff(self):
        report = engine_inspect(self.pdf1, self.pdf2)
        self.assertEqual(report["page_count"], 3)
        self.assertTrue(report["pdf_version"])
        self.assertIn("pages", report)
        self.assertIn("comparison", report)
        self.assertEqual(report["comparison"]["doc1_pages"], 3)
        self.assertEqual(report["comparison"]["doc2_pages"], 2)

    def test_pipeline_atomic_execution(self):
        recipe = [
            {"verb": "compose", "options": {"page_selection": "1-2", "rotation": 180}},
            {"verb": "transform", "options": {"mode": "compress", "level": "medium"}},
            {"verb": "protect", "options": {"mode": "encrypt", "password": "safe"}},
        ]
        out_bytes, mime, name = engine_pipeline(
            [("source.pdf", self.pdf1)],
            recipe,
        )
        self.assertEqual(mime, "application/pdf")
        doc = fitz.open(stream=out_bytes, filetype="pdf")
        self.assertTrue(doc.is_encrypted)
        self.assertTrue(doc.authenticate("safe"))
        self.assertEqual(doc.page_count, 2)
        self.assertEqual(doc[0].rotation, 180)
        doc.close()

    def test_pipeline_default_ui_recipe_round_trip(self):
        recipe = [
            {"verb": "compose", "options": {"target_size": "a4"}},
            {"verb": "transform", "options": {"mode": "compress", "level": "lossless"}},
            {"verb": "protect", "options": {"mode": "sanitize"}},
        ]
        output, mime, filename = engine_pipeline([("input.pdf", self.pdf1)], recipe)
        self.assertEqual(mime, "application/pdf")
        self.assertEqual(filename, "sanitized.pdf")
        result = fitz.open(stream=output, filetype="pdf")
        self.assertEqual(result.page_count, 3)
        self.assertAlmostEqual(result[0].rect.width, 595.28, places=1)
        result.close()

    def test_batch_runs_each_input_and_reports_failures(self):
        output, mime, filename = engine_batch(
            [("first.pdf", self.pdf1), ("broken.pdf", b"not a pdf")],
            [{"verb": "transform", "options": {"mode": "compress"}}],
        )
        self.assertEqual((mime, filename), ("application/zip", "batch_results.zip"))
        with zipfile.ZipFile(io.BytesIO(output)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual((manifest["succeeded"], manifest["failed"]), (1, 1))
            self.assertEqual(manifest["results"][0]["status"], "succeeded")
            self.assertEqual(manifest["results"][1]["status"], "failed")
            result = fitz.open(stream=archive.read("first_processed.pdf"), filetype="pdf")
            self.assertEqual(result.page_count, 3)
            result.close()

    def test_batch_api_returns_result_archive(self):
        response = TestClient(app).post(
            "/api/v1/batch",
            files=[
                ("files", ("first.pdf", self.pdf1, "application/pdf")),
                ("files", ("second.pdf", self.pdf2, "application/pdf")),
            ],
            data={"recipe": json.dumps([
                {"verb": "transform", "options": {"mode": "compress"}},
            ])},
        )
        self.assertEqual(response.status_code, 200, response.text)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["succeeded"], 2)

    def test_pdf_office_and_odf_text_conversions_round_trip(self):
        for mode, extension in (
            ("to_docx", ".docx"),
            ("to_xlsx", ".xlsx"),
            ("to_pptx", ".pptx"),
            ("to_odt", ".odt"),
            ("to_ods", ".ods"),
            ("to_odp", ".odp"),
        ):
            with self.subTest(mode=mode):
                converted, _, filename = engine_transform(self.pdf1, {"mode": mode})
                self.assertTrue(filename.endswith(extension))
                restored, mime, _ = engine_transform(
                    converted,
                    {"mode": "office_to_pdf", "input_filename": filename},
                )
                self.assertEqual(mime, "application/pdf")
                doc = fitz.open(stream=restored, filetype="pdf")
                extracted = "\n".join(page.get_text() for page in doc)
                self.assertIn("Doc1 Page 1", extracted)
                doc.close()

    def test_local_html_markdown_and_email_to_pdf(self):
        examples = (
            ("page.html", b"<h1>Local page</h1><p>Hello PDF</p><script>hidden secret</script><img src='http://127.0.0.1:1/private'>", "Hello PDF"),
            ("notes.md", b"# Notes\n\n- **Useful** [link](https://example.test)", "Useful link"),
            ("mail.eml", b"From: sender@example.test\nTo: receiver@example.test\nSubject: Mail subject\nContent-Type: text/plain; charset=utf-8\n\nEmail body", "Email body"),
        )
        for filename, payload, expected in examples:
            with self.subTest(filename=filename):
                output, mime, _ = engine_transform(
                    payload,
                    {"mode": "text_to_pdf", "input_filename": filename},
                )
                self.assertEqual(mime, "application/pdf")
                doc = fitz.open(stream=output, filetype="pdf")
                text = "\n".join(page.get_text() for page in doc)
                self.assertIn(expected, text)
                self.assertNotIn("hidden secret", text)
                self.assertNotIn("private", text)
                doc.close()

    def test_fastapi_routes_registered(self):
        # Verify all core primitives and discovery endpoints are properly mounted
        routes = {
            route.path: getattr(route, "methods", set())
            for route in app.routes
            if hasattr(route, "path")
        }
        
        expected_endpoints = {
            "/health": {"GET"},
            "/api": {"GET"},
            "/api/tools": {"GET"},
            "/api/status": {"GET"},
            "/api/v1/compose": {"POST"},
            "/api/v1/transform": {"POST"},
            "/api/v1/protect": {"POST"},
            "/api/v1/inspect": {"POST"},
            "/api/v1/pipeline": {"POST"},
            "/api/v1/batch": {"POST"},
        }
        
        for path, methods in expected_endpoints.items():
            self.assertIn(path, routes, f"Endpoint {path} not registered in FastAPI routes")
            for m in methods:
                self.assertIn(m, routes[path], f"Method {m} not allowed on {path}")


if __name__ == "__main__":
    unittest.main()
