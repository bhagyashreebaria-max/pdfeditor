"""
Prism Document Studio & Engine - HTTP Service
----------------------------------------------
Provides the HTTP API and serves the interactive Document Studio.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import List

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.engine import (
    EngineError,
    MAX_FILE_BYTES,
    engine_compose,
    engine_batch,
    engine_inspect,
    engine_pipeline,
    engine_protect,
    engine_transform,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("prism-document-engine")

STATIC_DIR = Path(__file__).parent / "static"
app = FastAPI(title="Prism Document Studio & Engine", docs_url=None, redoc_url=None)

# Concurrency & Resource Bounding
try:
    MAX_CONCURRENT_JOBS = int(os.environ.get("PRISM_MAX_CONCURRENT_JOBS", "8"))
except ValueError:
    MAX_CONCURRENT_JOBS = 8

MAX_INPUT_FILES = 64
MAX_UPLOAD_BYTES = MAX_FILE_BYTES  # 20 GiB


class ProcessingLimiter:
    """Event-loop safe concurrency limiter."""

    def __init__(self, limit: int):
        self.limit = limit
        self._semaphores: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}

    async def __aenter__(self):
        loop = asyncio.get_running_loop()
        sem = self._semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self.limit)
            self._semaphores[loop] = sem
        await sem.acquire()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        try:
            loop = asyncio.get_running_loop()
            sem = self._semaphores.get(loop)
            if sem is not None:
                sem.release()
        except RuntimeError:
            pass


processing_slots = ProcessingLimiter(MAX_CONCURRENT_JOBS)

configured_origins = os.environ.get("PRISM_ALLOWED_ORIGINS") or os.environ.get("PAPERTRAIL_ALLOWED_ORIGINS")
ALLOWED_ORIGINS = {
    origin.strip()
    for origin in (
        configured_origins.split(",")
        if configured_origins
        else ["http://127.0.0.1:8000", "http://localhost:8000"]
    )
    if origin.strip()
}

allowed_hosts = [
    host.strip()
    for host in (os.environ.get("PRISM_ALLOWED_HOSTS") or os.environ.get("PAPERTRAIL_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver")).split(",")
    if host.strip()
]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS) if ALLOWED_ORIGINS else ["*"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    return {"status": "ok", "engine": "prism-document-engine", "concurrency_limit": MAX_CONCURRENT_JOBS}


@app.get("/api")
async def api_index():
    return {
        "engine": "prism-document-engine",
        "architecture": "composable-primitives",
        "version": "2.0.0",
        "primitives": [
            {"verb": "compose", "path": "/api/v1/compose", "description": "Merge, slice, reorder, duplicate, rotate, blank, N-up, page numbers, watermarks, text/image/QR stamps, Bates numbers, borders, and backgrounds"},
            {"verb": "transform", "path": "/api/v1/transform", "description": "Compression, color adjustment, PDF overlay/booklet/single-page layout, raster/vector/CBZ/XML/RTF/text/Office/ODF conversion, metadata, bookmarks, annotations, forms, page edits, embedded-content workflows, and linearization"},
            {"verb": "protect", "path": "/api/v1/protect", "description": "AES-256 encryption, password removal, selectable-text, regex, and manual page-region redaction, digital signing"},
            {"verb": "inspect", "path": "/api/v1/inspect", "description": "Document structure telemetry, fonts, images, text diff, and rasterized visual comparison metrics"},
            {"verb": "pipeline", "path": "/api/v1/pipeline", "description": "Atomic chained multi-op execution in memory"},
            {"verb": "batch", "path": "/api/v1/batch", "description": "Apply one pipeline independently to multiple files and download a result ZIP with a per-file manifest"},
        ],
        "endpoints": [
            "/api",
            "/api/tools",
            "/api/status",
            "/api/inspect",
            "/api/process/{tool}",
            "/api/v1/compose",
            "/api/v1/transform",
            "/api/v1/protect",
            "/api/v1/inspect",
            "/api/v1/pipeline",
            "/api/v1/batch",
        ],
    }


@app.get("/api/tools")
@app.get("/api/engine/capabilities")
async def get_capabilities():
    """Return engine capabilities."""
    return [
        {"id": "compose", "name": "Document Composer", "category": "Core Primitives", "status": "ready"},
        {"id": "transform", "name": "Document Transformer", "category": "Core Primitives", "status": "ready"},
        {"id": "protect", "name": "Security & Protection", "category": "Core Primitives", "status": "ready"},
        {"id": "inspect", "name": "Structural Telemetry & Diff", "category": "Core Primitives", "status": "ready"},
        {"id": "pipeline", "name": "Composable Pipeline", "category": "Core Primitives", "status": "ready"},
        {"id": "batch", "name": "Independent Batch Processing", "category": "Core Primitives", "status": "ready"},
        # Aliases for compatibility
        {"id": "merge", "name": "Merge", "category": "Compose", "status": "ready"},
        {"id": "split", "name": "Split & Slice", "category": "Compose", "status": "ready"},
        {"id": "rotate", "name": "Rotate", "category": "Compose", "status": "ready"},
        {"id": "reorder", "name": "Reorder", "category": "Compose", "status": "ready"},
        {"id": "duplicate-pages", "name": "Duplicate Pages", "category": "Compose", "status": "ready"},
        {"id": "qr-stamp", "name": "Generate and Stamp QR Codes", "category": "Compose", "status": "ready"},
        {"id": "annotate", "name": "Text Annotations", "category": "Transform", "status": "ready"},
        {"id": "fill-form", "name": "Fill Text Form Fields", "category": "Transform", "status": "ready"},
        {"id": "flatten-form", "name": "Flatten Form Fields", "category": "Transform", "status": "ready"},
        {"id": "page-editing", "name": "Delete, Rotate, Resize & Insert Pages", "category": "Transform", "status": "ready"},
        {"id": "extract-images", "name": "Extract Embedded Images", "category": "Transform", "status": "ready"},
        {"id": "remove-images", "name": "Remove Embedded Images from PDF", "category": "Transform", "status": "ready"},
        {"id": "attachments", "name": "Extract or Remove Attachments", "category": "Transform", "status": "ready"},
        {"id": "annotations", "name": "Flatten or Remove Annotations", "category": "Transform", "status": "ready"},
        {"id": "split-ranges", "name": "Split by Custom Page Ranges", "category": "Transform", "status": "ready"},
        {"id": "page-labels", "name": "Add or Clear Page Labels", "category": "Transform", "status": "ready"},
        {"id": "blank-pages", "name": "Remove Blank Pages", "category": "Transform", "status": "ready"},
        {"id": "content-crop", "name": "Crop to Detected Content", "category": "Transform", "status": "ready"},
        {"id": "export-fonts-links", "name": "Export Fonts and Link Data", "category": "Transform", "status": "ready"},
        {"id": "reverse-pages", "name": "Reverse Page Order", "category": "Transform", "status": "ready"},
        {"id": "replace-text", "name": "Replace or Remove Matching Text", "category": "Transform", "status": "ready"},
        {"id": "remove-links", "name": "Remove Hyperlinks", "category": "Transform", "status": "ready"},
        {"id": "add-attachment", "name": "Add Embedded Attachment", "category": "Transform", "status": "ready"},
        {"id": "remove-bookmarks", "name": "Remove PDF Bookmarks", "category": "Transform", "status": "ready"},
        {"id": "add-links", "name": "Add Hyperlinks to Page Regions", "category": "Transform", "status": "ready"},
        {"id": "export-annotations", "name": "Export Annotation Data", "category": "Transform", "status": "ready"},
        {"id": "to-json", "name": "Export Text Blocks as JSON", "category": "Transform", "status": "ready"},
        {"id": "grayscale", "name": "Convert to Grayscale", "category": "Transform", "status": "ready"},
        {"id": "to-text", "name": "Export Text", "category": "Transform", "status": "ready"},
        {"id": "to-docx", "name": "Export Selectable Text to DOCX", "category": "Conversion", "status": "ready"},
        {"id": "to-xlsx", "name": "Export Selectable Text to XLSX", "category": "Conversion", "status": "ready"},
        {"id": "to-pptx", "name": "Export Selectable Text to PPTX", "category": "Conversion", "status": "ready"},
        {"id": "to-odt", "name": "Export Selectable Text to ODT", "category": "Conversion", "status": "ready"},
        {"id": "to-ods", "name": "Export Selectable Text to ODS", "category": "Conversion", "status": "ready"},
        {"id": "to-odp", "name": "Export Selectable Text to ODP", "category": "Conversion", "status": "ready"},
        {"id": "office-to-pdf", "name": "Convert Office and ODF Documents to PDF", "category": "Conversion", "status": "ready"},
        {"id": "local-text-to-pdf", "name": "Convert Local HTML, Markdown, or EML to PDF", "category": "Conversion", "status": "ready"},
        {"id": "to-markdown", "name": "Export Markdown", "category": "Transform", "status": "ready"},
        {"id": "metadata", "name": "Edit Metadata", "category": "Transform", "status": "ready"},
        {"id": "extract-pages", "name": "Extract Selected Pages", "category": "Transform", "status": "ready"},
        {"id": "split-pages", "name": "Split Into Single-Page PDFs", "category": "Transform", "status": "ready"},
        {"id": "split-even-odd", "name": "Separate Odd and Even Pages", "category": "Transform", "status": "ready"},
        {"id": "split-by-count", "name": "Split Every N Pages", "category": "Transform", "status": "ready"},
        {"id": "split-by-size", "name": "Split by Maximum PDF Size", "category": "Transform", "status": "ready"},
        {"id": "split-by-text", "name": "Split at Text Section Dividers", "category": "Transform", "status": "ready"},
        {"id": "extract-tables", "name": "Detect and Export Tables", "category": "Transform", "status": "ready"},
        {"id": "to-csv", "name": "Export Text Blocks as CSV", "category": "Transform", "status": "ready"},
        {"id": "to-html", "name": "Export Text Layout as HTML", "category": "Transform", "status": "ready"},
        {"id": "to-xml", "name": "Export Text Blocks as XML", "category": "Transform", "status": "ready"},
        {"id": "to-rtf", "name": "Export Selectable Text as RTF", "category": "Transform", "status": "ready"},
        {"id": "adjust-colors", "name": "Adjust Brightness, Contrast & Saturation", "category": "Transform", "status": "ready"},
        {"id": "overlay", "name": "Overlay Two PDFs", "category": "Transform", "status": "ready"},
        {"id": "booklet", "name": "Impose Pages as a Booklet", "category": "Transform", "status": "ready"},
        {"id": "to-single-page", "name": "Combine Pages into One Long Page", "category": "Transform", "status": "ready"},
        {"id": "auto-rename", "name": "Rename from Metadata or Page Text", "category": "Transform", "status": "ready"},
        {"id": "show-javascript", "name": "Inspect Embedded JavaScript", "category": "Inspect", "status": "ready"},
        {"id": "validate-signatures", "name": "Validate PDF Digital Signatures", "category": "Protect", "status": "ready"},
        {"id": "normalize-rotation", "name": "Make Page Rotation Permanent", "category": "Transform", "status": "ready"},
        {"id": "repair", "name": "Repair and Rewrite PDF Structure", "category": "Transform", "status": "ready"},
        {"id": "to-images", "name": "Export Pages as Images", "category": "Transform", "status": "ready"},
        {"id": "to-cbz", "name": "Convert PDF to CBZ Comic Archive", "category": "Transform", "status": "ready"},
        {"id": "from-cbz", "name": "Convert CBZ Comic Archive to PDF", "category": "Transform", "status": "ready"},
        {"id": "to-svg", "name": "Export Pages as Vector SVG", "category": "Transform", "status": "ready"},
        {"id": "linearize", "name": "Optimize for Web Viewing", "category": "Transform", "status": "ready"},
        {"id": "bookmarks", "name": "Add Bookmarks", "category": "Transform", "status": "ready"},
        {"id": "compress", "name": "Compress", "category": "Transform", "status": "ready"},
        {"id": "encrypt", "name": "Encrypt", "category": "Protect", "status": "ready"},
        {"id": "decrypt", "name": "Decrypt", "category": "Protect", "status": "ready"},
        {"id": "redact", "name": "Permanent Text Redaction", "category": "Protect", "status": "ready"},
        {"id": "regex-redact", "name": "Permanent Regex Redaction", "category": "Protect", "status": "ready"},
        {"id": "manual-redact", "name": "Permanent Page-Region Redaction", "category": "Protect", "status": "ready"},
        {"id": "sign", "name": "PKCS#12 Digital Signature", "category": "Protect", "status": "ready"},
        {"id": "sanitize", "name": "Remove Metadata and Annotations", "category": "Protect", "status": "ready"},
    ]


@app.get("/api/status")
async def get_status():
    return {
        "status": "ready",
        "engine": "prism-document-engine",
        "max_concurrent_jobs": MAX_CONCURRENT_JOBS,
        "max_upload_bytes": MAX_FILE_BYTES,
    }


# ---------------------------------------------------------------------------
# CORE V1 ENDPOINTS
# ---------------------------------------------------------------------------

@app.post("/api/v1/compose")
async def api_compose(
    files: List[UploadFile] = File(...),
    plan: str = Form("{}"),
    stamp_image: UploadFile = File(None),
):
    try:
        plan_dict = json.loads(plan) if plan else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in 'plan': {exc}")
    if not isinstance(plan_dict, dict):
        raise HTTPException(status_code=400, detail="'plan' must be a JSON object.")

    file_payloads = []
    for f in files:
        data = await f.read()
        file_payloads.append((f.filename or "document.pdf", data))
    if stamp_image:
        image_data = await stamp_image.read()
        if len(image_data) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Stamp image exceeds the 10 MiB limit.")
        image_options = plan_dict.get("image_stamp") or {}
        if not isinstance(image_options, dict):
            raise HTTPException(status_code=400, detail="'image_stamp' options must be an object.")
        image_options["data"] = image_data
        plan_dict["image_stamp"] = image_options

    async with processing_slots:
        try:
            out_bytes, mime, name = await run_in_threadpool(engine_compose, file_payloads, plan_dict)
        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return Response(
        content=out_bytes,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Output-Bytes": str(len(out_bytes)),
        },
    )


@app.post("/api/v1/transform")
async def api_transform(
    files: List[UploadFile] = File(...),
    options: str = Form("{}"),
    attachment: UploadFile = File(None),
):
    if not files:
        raise HTTPException(status_code=400, detail="Document file is required.")

    try:
        opt_dict = json.loads(options) if options else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in 'options': {exc}")
    if not isinstance(opt_dict, dict):
        raise HTTPException(status_code=400, detail="'options' must be a JSON object.")

    opt_dict.setdefault("input_filename", files[0].filename or "document.pdf")
    data = await files[0].read()
    secondary_data = None
    if opt_dict.get("mode") == "overlay":
        if len(files) != 2:
            raise HTTPException(status_code=400, detail="Overlay requires exactly two PDF files.")
        secondary_data = await files[1].read()
    if attachment:
        attachment_data = await attachment.read()
        if len(attachment_data) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Attachment exceeds the 10 MiB limit.")
        opt_dict["attachment_data"] = attachment_data
        opt_dict["attachment_name"] = attachment.filename or "attachment.bin"

    async with processing_slots:
        try:
            out_bytes, mime, name = await run_in_threadpool(
                engine_transform,
                data,
                opt_dict,
                secondary_data,
            )
        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return Response(
        content=out_bytes,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Output-Bytes": str(len(out_bytes)),
        },
    )


@app.post("/api/v1/protect")
async def api_protect(
    files: List[UploadFile] = File(...),
    certificate: UploadFile = File(None),
    options: str = Form("{}"),
):
    if not files:
        raise HTTPException(status_code=400, detail="Document file is required.")

    try:
        opt_dict = json.loads(options) if options else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in 'options': {exc}")

    data = await files[0].read()
    cert_data = await certificate.read() if certificate else None

    async with processing_slots:
        try:
            out_bytes, mime, name = await run_in_threadpool(engine_protect, data, opt_dict, cert_data)
        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return Response(
        content=out_bytes,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Output-Bytes": str(len(out_bytes)),
        },
    )


@app.post("/api/v1/inspect")
@app.post("/api/inspect")
async def api_inspect(
    files: List[UploadFile] = File(...),
):
    if not files:
        raise HTTPException(status_code=400, detail="Document file is required.")

    data1 = await files[0].read()
    data2 = await files[1].read() if len(files) > 1 else None

    async with processing_slots:
        try:
            report = await run_in_threadpool(engine_inspect, data1, data2)
        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return report


@app.post("/api/v1/pipeline")
async def api_pipeline(
    files: List[UploadFile] = File(...),
    recipe: str = Form("[]"),
    certificate: UploadFile = File(None),
):
    try:
        recipe_list = json.loads(recipe) if recipe else []
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in 'recipe': {exc}")

    file_payloads = []
    for f in files:
        data = await f.read()
        file_payloads.append((f.filename or "document.pdf", data))

    cert_data = await certificate.read() if certificate else None

    async with processing_slots:
        try:
            out_bytes, mime, name = await run_in_threadpool(engine_pipeline, file_payloads, recipe_list, cert_data)
        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return Response(
        content=out_bytes,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Output-Bytes": str(len(out_bytes)),
        },
    )


@app.post("/api/v1/batch")
async def api_batch(
    files: List[UploadFile] = File(...),
    recipe: str = Form("[]"),
    certificate: UploadFile = File(None),
):
    if not files:
        raise HTTPException(status_code=400, detail="At least one input file is required.")
    if len(files) > MAX_INPUT_FILES:
        raise HTTPException(status_code=413, detail=f"Batch accepts at most {MAX_INPUT_FILES} files.")
    try:
        recipe_list = json.loads(recipe) if recipe else []
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in 'recipe': {exc}")
    if not isinstance(recipe_list, list) or not all(isinstance(step, dict) for step in recipe_list):
        raise HTTPException(status_code=400, detail="'recipe' must be a JSON array of operation objects.")

    file_payloads = []
    total_bytes = 0
    for uploaded in files:
        content = await uploaded.read(MAX_UPLOAD_BYTES - total_bytes + 1)
        total_bytes += len(content)
        if total_bytes > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Batch input exceeds the 20 GiB request limit.")
        file_payloads.append((uploaded.filename or "document.pdf", content))
    cert_data = await certificate.read() if certificate else None
    if cert_data and len(cert_data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Signing certificate exceeds the 10 MiB limit.")

    async with processing_slots:
        try:
            out_bytes, mime, name = await run_in_threadpool(
                engine_batch, file_payloads, recipe_list, cert_data
            )
        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return Response(
        content=out_bytes,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Output-Bytes": str(len(out_bytes)),
        },
    )


# ---------------------------------------------------------------------------
# ADAPTER LAYER FOR COMPATIBILITY WITH EXISTING AUTOMATION & TESTS
# ---------------------------------------------------------------------------

@app.post("/api/process/{tool_id}")
async def process_tool_adapter(
    tool_id: str,
    request: Request,
    files: List[UploadFile] = File(default=[]),
    certificate: UploadFile = File(default=None),
):
    # Form data extraction
    form_data = await request.form()
    
    # Check total upload size
    total_in = 0
    file_list = []
    for f in files:
        content = await f.read()
        total_in += len(content)
        file_list.append((f.filename or "input.pdf", content))

    if total_in > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Payload exceeds maximum permitted size.")

    cert_content = await certificate.read() if certificate else None

    # Handle actions via engine primitives
    tid = tool_id.lower()
    async with processing_slots:
        try:
            if tid == "merge":
                ranges = form_data.get("ranges")
                plan = {"page_selection": ranges} if ranges else {}
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, plan)

            elif tid in ("split", "extract"):
                ranges = form_data.get("ranges") or form_data.get("page_ranges") or "1"
                plan = {"page_selection": str(ranges)}
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, plan)

            elif tid == "rotate":
                angle = int(form_data.get("angle", 90))
                plan = {"rotation": angle}
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, plan)

            elif tid == "reorder":
                order = form_data.get("order") or form_data.get("page_order")
                plan = {"page_selection": str(order)} if order else {}
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, plan)

            elif tid == "reverse-pages":
                plan = {"reverse": True}
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, plan)

            elif tid == "insert-blank":
                after = form_data.get("after_page") or "1"
                plan = {"insert_blanks": [int(after)]}
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, plan)

            elif tid == "image-to-pdf":
                out_bytes, mime, name = await run_in_threadpool(engine_compose, file_list, {})

            elif tid == "compress":
                level = form_data.get("level", "medium")
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], {"mode": "compress", "level": level})

            elif tid == "annotate":
                options = json.loads(form_data.get("options") or "{}")
                options["mode"] = "annotate"
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], options)

            elif tid == "grayscale":
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], {"mode": "grayscale"})

            elif tid == "linearize":
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], {"mode": "linearize"})

            elif tid == "pdf-to-images":
                fmt = form_data.get("format", "png")
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], {"mode": "to_images", "image_format": fmt})

            elif tid == "pdf-to-text":
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], {"mode": "to_text"})

            elif tid == "pdf-to-markdown":
                out_bytes, mime, name = await run_in_threadpool(engine_transform, file_list[0][1], {"mode": "to_markdown"})

            elif tid == "encrypt":
                pw = form_data.get("password") or form_data.get("user_password") or ""
                owner_pw = form_data.get("owner_password") or pw
                out_bytes, mime, name = await run_in_threadpool(
                    engine_protect, file_list[0][1], {"mode": "encrypt", "password": pw, "owner_password": owner_pw}
                )

            elif tid == "decrypt":
                pw = form_data.get("password") or ""
                out_bytes, mime, name = await run_in_threadpool(
                    engine_protect, file_list[0][1], {"mode": "decrypt", "password": pw}
                )

            elif tid in ("sanitize", "remove-metadata"):
                out_bytes, mime, name = await run_in_threadpool(
                    engine_protect, file_list[0][1], {"mode": "sanitize"}
                )

            elif tid == "sign":
                pw = form_data.get("password") or form_data.get("cert_password") or ""
                out_bytes, mime, name = await run_in_threadpool(
                    engine_protect, file_list[0][1], {"mode": "sign", "password": pw}, cert_data=cert_content
                )

            elif tid == "compare-text":
                doc2 = file_list[1][1] if len(file_list) > 1 else None
                report = await run_in_threadpool(engine_inspect, file_list[0][1], doc2)
                return JSONResponse(content=report)

            elif tid == "batch":
                steps_json = form_data.get("steps") or "[]"
                recipe = json.loads(steps_json)
                out_bytes, mime, name = await run_in_threadpool(
                    engine_pipeline, file_list, recipe, cert_data=cert_content
                )

            else:
                raise HTTPException(status_code=404, detail=f"Operation '{tool_id}' is not supported or has been retired.")

        except EngineError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message)

    return Response(
        content=out_bytes,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Input-Bytes": str(total_in),
            "X-Output-Bytes": str(len(out_bytes)),
        },
    )


# Serve Static Assets
if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
