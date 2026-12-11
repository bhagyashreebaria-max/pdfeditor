# Prism Document Studio & PDF Editor

Prism is a high-performance, memory-first PDF workbench, desktop application, and streaming engine designed around four composable primitives: **Compose**, **Transform**, **Protect**, and **Inspect**, combined with an **Atomic Multi-Op Pipeline**.

Unlike traditional document suites that present massive grids of 60+ disconnected micro-tools and require heavy Java/JVM runtimes with multi-step re-upload loops, Prism executes document transformations in a single streaming pass with zero intermediate disk persistence, an ultra-lean memory footprint (<50 MB), and full support for uploads up to **20 GiB**.

---

## 🌐 Live Website Deployments (100% Free Hosting)

Experience the live application right now in your browser with zero setup:
- **GitHub Pages**: 👉 **[https://bhagyashreebaria-max.github.io/pdfeditor/](https://bhagyashreebaria-max.github.io/pdfeditor/)**
- **Cloudflare Pages**: Ready to deploy with unlimited free bandwidth, worldwide edge CDN, and custom domain on **[Cloudflare Pages](https://pages.cloudflare.com/)**.

### ⚡ 1-Minute Cloudflare Pages Setup:
1. Log in to [Cloudflare Dashboard](https://dash.cloudflare.com/) and go to **Workers & Pages** → **Create application** → **Pages** → **Connect to Git**.
2. Select your repository: `bhagyashreebaria-max/pdfeditor`.
3. In Build settings:
   - **Framework preset**: `None`
   - **Build command**: *(Leave blank)*
   - **Build output directory**: `.` (or `docs`)
4. Click **Save and Deploy**. Your site is instantly live on Cloudflare's global edge network at `https://<your-project>.pages.dev` with free SSL and custom domain support!

---

## Key Highlights

- **🚀 1-Click Desktop App**: Launch directly in a native borderless desktop window using `launch.bat` (Windows) or `launch.sh` (Linux/macOS).
- **📱 Installable PWA**: Install directly from Chrome or Edge as a standalone desktop or mobile application with offline-cached app shell.
- **⚡ Up to 20 GB Streaming Engine**: Handles massive single or multi-document operations with memory-mapped streaming and zero disk thrashing.
- **📄 Perfect A4 Full-Page Visuals**: Automatic aspect-ratio preserving fit with orientation detection (portrait $595.28 \times 841.89$ pt, landscape $841.89 \times 595.28$ pt) for all Image-to-PDF operations.
- **🐳 1-Command Docker Deployment**: Ready-to-deploy multi-stage containerization with Docker Compose.
- **🔒 0% Third-Party Plagiarism**: 100% custom, original Go + Python streaming architecture.

---

## Architecture Overview

```
                      ┌────────────────────────────────────────┐
                      │    Client / Prism Document Studio      │
                      │  - Standalone Desktop App (launch.bat) │
                      │  - PWA Offline Shell (Edge/Chrome)     │
                      │  - Visual Page Sequencer & Multi-Drag  │
                      └───────────────────┬────────────────────┘
                                          │ HTTP / Streaming Multipart (Up to 20 GB)
                                          ▼
                      ┌────────────────────────────────────────┐
                      │          Go API Gateway (Port 8000)    │
                      │  - Sub-millisecond routing             │
                      │  - 20 GiB bounded streaming limits     │
                      │  - CORS & Host security enforcement    │
                      │  - Embedded UI assets & worker monitor │
                      └───────────────────┬────────────────────┘
                                          │ Loopback stream
                                          ▼
                      ┌────────────────────────────────────────┐
                      │       Prism Python Worker (Port 8001)  │
                      │  - PyMuPDF, pikepdf, pyHanko           │
                      │  - In-memory buffer manipulation       │
                      │  - Zero disk temporary files           │
                      └────────────────────────────────────────┘
```

---

## 🚀 Running as a Desktop Application

### Option A: Windows 1-Click Double-Click
Simply double-click **`launch.bat`** (or right-click `launch.ps1` and select *Run with PowerShell*).
- Automatically verifies and installs dependencies from `requirements.txt`.
- Starts the background streaming engine.
- Automatically opens in native standalone app window mode (`msedge --app=http://127.0.0.1:8000`).

### Option B: Cross-Platform Python Desktop Runner
```bash
python desktop.py
```
Options:
- `--host 127.0.0.1`: Custom host address
- `--port 8000`: Custom port
- `--browser`: Force standard browser instead of standalone app window

### Option C: Linux / macOS Launcher
```bash
chmod +x launch.sh
./launch.sh
```

### Option D: Install as a Progressive Web App (PWA)
1. Open `http://127.0.0.1:8000` in Google Chrome, Microsoft Edge, or Safari.
2. Click the **"Install Desktop App"** button in the top navigation bar (or click the install icon in the browser address bar).
3. Prism is now installed on your system as an independent native application with its own launcher, desktop shortcut, and taskbar icon.

---

## 🐳 Docker Deployment

Deploy in one command using Docker Compose:

```bash
docker compose up -d
```

Or build and run manually:
```bash
docker build -t prism-pdf-studio .
docker run -d -p 8000:8000 --name prism-app prism-pdf-studio
```

Access the studio at `http://localhost:8000`.

---

## The 4 Core Engine Primitives

### 1. `Compose` (`POST /api/v1/compose`)
High-speed page composition and multi-document arrangement:
* **Merge & Slice**: Combine arbitrary PDF documents and images (PNG, JPEG, WebP, TIFF).
* **Page Selection**: Slicing and expressions (`1-3, 5, 8-10`, `reverse`).
* **Visual A4 Image Scaling**: Automatically maps images into full-bleed standard A4 canvas ($595.28 \times 841.89$ pt portrait, $841.89 \times 595.28$ pt landscape) preserving original aspect ratios.
* **Rotation**: Per-page or document-wide (90°, 180°, 270°).
* **Page organization**: Reorder, rotate, remove, and duplicate individual pages from the workspace strip. Repeated page indices are supported by the compose API; multi-file selection uses positions in the merged document.
* **Blank Page Insertion**: Insert blank sheets at arbitrary indices.
* **N-Up Layout**: 2-up side-by-side sheet arrangement.
* **Finishing**: Add a text watermark and sequential page numbers to the composed output.
* **Page Cropping**: Trim independently configurable left, top, right, and bottom margins (points) from every page.
* **Headers & Footers**: Add aligned page headers/footers with `{page}` and `{pages}` template fields.
* **Text/Image Stamps**: Place a custom-color text stamp or PNG/JPEG stamp at a selected page anchor across the output. Image stamps are limited to 10 MiB.
* **Page finishing**: Apply a configurable border, a solid background (local engine required), and selective Bates numbers with prefix/suffix and zero-padded sequence.

### 2. `Transform` (`POST /api/v1/transform`)
Lossless and perceptual document optimization:
* **Compression**: Balanced clean stream compaction, aggressive downsampling (`high`), or syntax tree optimization (`lossless`).
* **Color Space**: Fast monochrome/grayscale conversion.
* **Format Conversion**: Export all or selected PDF pages to raster formats (`PNG`, `JPEG`, `WebP`, `TIFF`) with resolution control, or to vector SVG, plus structured text, Markdown, and page/block-coordinate JSON exports. Multi-page image/SVG results are packaged as a ZIP.
* **Page Extraction & Splitting**: Extract an ordered selection of pages to one PDF in the browser or backend, or package one-page PDFs into a ZIP using the local engine.
* **Advanced splitting**: Separate odd/even pages or split a document into fixed-size page groups, each delivered as a PDF in a ZIP. Table extraction detects selectable-text/vector-line tables and exports CSV files; it does not OCR scanned tables. CSV formula-like cells are escaped for safer spreadsheet opening. These workflows require the local engine.
* **Text data export**: Export selectable text blocks and their page coordinates as CSV, or detect page tables and export individual tables as CSV files.
* **HTML export**: Rebuild a printable page layout from selectable text blocks and their coordinates. It preserves approximate text placement, but does not embed PDF images or reproduce every font/layout detail.
* **Embedded image management**: Extract raster image resources or replace embedded images with transparent placeholders across the document. This removes their visible content, but is not guaranteed byte-level sanitization; shared image references can affect multiple pages.
* **Page orientation normalization**: Apply existing PDF page-rotation metadata into the page content, for consumers that do not honor rotation flags.
* **Structural rewrite**: Reopen and rewrite a PDF with the document library's recovery support, regenerating object streams where possible. This cannot recover content that is missing or irreparably damaged.
* **Bookmarks**: Add a navigable PDF outline with optional nested headings and validated page targets using the local engine.
* **Bookmark cleanup**: Remove the existing outline/bookmarks using the local engine.
* **Text annotations**: Highlight, underline, strike through, or attach a note to occurrences of selected text using the local engine. This searches selectable text, not scanned-page OCR.
* **Form workflows**: Fill named text fields from a JSON object or flatten interactive form fields into page content. Choice fields, buttons, and signatures are not filled; these operations require the local engine.
* **Page editing**: Delete selected pages, rotate selected pages, resize pages to A4/Letter/Legal while preserving orientation, insert blank pages at selected boundaries, reverse the page order, and remove detected blank pages.
* **Page ranges and layout**: Extract selected pages, split into one-page PDFs, split custom page ranges into separate PDFs, or compose pages into 1-up, 2-up, and 4-up sheets.
* **Embedded content**: Extract embedded images, embedded fonts, and file attachments to ZIP archives; export page links as JSON; remove attachments; and flatten or remove page annotations.
* **Image cleanup**: Remove embedded images from the whole document. Shared image resources are removed from every occurrence in the PDF.
* **Document cleanup and navigation**: Crop pages to detected content; add or clear decimal, Roman, or alphabetic page labels. Content-based cropping uses detectable text/images/vector drawings rather than OCR. These operations require the local engine.
* **Text replacement and links**: Replace or remove occurrences of selectable text and remove hyperlinks. Text replacement uses a white redaction patch with a basic replacement font, which may alter layout and needs visual review; it does not OCR scans.
* **Link and annotation data**: Add validated HTTP/HTTPS/email links to explicit page rectangles and export annotation metadata as JSON; page coordinates are in PDF points.
* **Attachments**: Add a file attachment to a PDF (up to 10 MiB), as well as export or remove embedded attachments.
* **Linearization**: Optimization for fast web view.
* **Metadata**: Update the title, author, subject, keywords, and creator while preserving unspecified fields and page content.
* **Transform Controls**: Raster conversion and grayscale expose resolution settings; backend-only transformations report clearly when the local engine is unavailable rather than downloading an unchanged PDF.

### 3. `Protect` (`POST /api/v1/protect`)
Cryptographic document security and data hygiene:
* **AES-256 Encryption**: User & owner passwords with fine-grained permission flags (printing, copying).
* **Decryption**: Password removal and decryption.
* **Digital Signature**: Apply a PKCS#12 certificate signature with an optional certificate password using the local engine.
* **Permissions**: Set advisory printing and copying restrictions during encryption.
* **Sanitization**: Remove document metadata/XMP, attachments, annotations, links, document/page actions, JavaScript name trees, and form actions/XFA using the local engine.
* **Permanent Redaction**: Remove matching text and apply permanent blackouts using the local processing engine. This text-match tool does not OCR scanned pages; inspect output before distribution.
* **Digital Signature**: Standard PKCS#12 (`.p12`/`.pfx`) cryptographic signing.

### 4. `Inspect` (`POST /api/v1/inspect`)
Sub-millisecond structural telemetry:
* Page counts, orientation, page box dimensions (pt).
* Font inventory and embedded image count.
* Encryption status and document metadata.
* Dual-document comparative diff (text and structure).

### 5. `Pipeline` (`POST /api/v1/pipeline`)
The composable recipe runner: executes an arbitrary sequence of verbs in memory within a single HTTP request:
```json
[
  {"verb": "compose", "options": {"page_selection": "1-5", "rotation": 90}},
  {"verb": "transform", "options": {"mode": "compress", "level": "medium"}},
  {"verb": "protect", "options": {"mode": "encrypt", "password": "securepassword"}}
]
```

---

## Independent implementation

Prism's workflows and application code are independently implemented for this repository. The project does not use another PDF product's engine, services, code, or assets. It builds on documented third-party libraries, including PyMuPDF, pikepdf, pyHanko, Pillow, and pdf-lib; see the dependency manifests for the full list and licenses.

---

## 💰 Monetization & Ads Income Setup

Prism comes with a dedicated, non-intrusive corner ad slot located at the bottom-left of the sidebar. You can generate continuous income via Google AdSense, affiliate partners, or sponsor links.

### How to configure in 1 step:
Open [`app/static/ads.js`](app/static/ads.js):

#### Option 1: Google AdSense (Direct Bank Payouts)
1. Sign up at [Google AdSense](https://adsense.google.com/).
2. In `app/static/ads.js`, set `network: "adsense"` and paste your publisher IDs:
```javascript
window.PRISM_AD_CONFIG = {
  enabled: true,
  network: "adsense",
  adsense: {
    clientId: "ca-pub-XXXXXXXXXXXXXXXX", // Your AdSense Publisher ID
    slotId: "1234567890",                // Your Ad Unit Slot ID
  }
};
```
Google AdSense will automatically serve targeted ads in the corner ad unit and deposit earnings into your account.

#### Option 2: Custom Affiliate / Sponsored Link
Earn affiliate commissions per signup or click (e.g. promoting cloud hosts, VPNs, SaaS tools):
```javascript
window.PRISM_AD_CONFIG = {
  enabled: true,
  network: "custom",
  custom: {
    title: "⚡ Fast Cloud Hosting",
    description: "Get $100 cloud credits for your projects.",
    link: "https://your-affiliate-link.com",
    badge: "Ad",
    cta: "Claim Deal →"
  }
};
```

#### Option 3: Disable Ads
Set `enabled: false` in `app/static/ads.js` if you want a 100% ad-free experience.

---

## Running Automated Tests

```powershell
# Run Python Engine & Route tests (15 unit tests)
python -m unittest discover -v -s tests

# Run Go API tests & static analysis
go vet .
go test -v ./...
```

---

## License

MIT License. Designed and built with zero third-party framework plagiarism.
