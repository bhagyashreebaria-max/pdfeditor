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
* **Blank Page Insertion**: Insert blank sheets at arbitrary indices.
* **N-Up Layout**: 2-up side-by-side sheet arrangement.

### 2. `Transform` (`POST /api/v1/transform`)
Lossless and perceptual document optimization:
* **Compression**: Balanced clean stream compaction, aggressive downsampling (`high`), or syntax tree optimization (`lossless`).
* **Color Space**: Fast monochrome/grayscale conversion.
* **Format Conversion**: PDF to raster image zip/single page (`PNG`, `JPEG`), structured text export, and Markdown with block delimiters.
* **Linearization**: Optimization for fast web view.

### 3. `Protect` (`POST /api/v1/protect`)
Cryptographic document security and data hygiene:
* **AES-256 Encryption**: User & owner passwords with fine-grained permission flags (printing, copying).
* **Decryption**: Password removal and decryption.
* **Sanitization**: Deep stripping of metadata, private XML, annotations, links, and JavaScript.
* **Permanent Redaction**: Text and coordinate redaction with permanent blackouts.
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

## Efficiency Comparison

| Metric | Traditional Legacy Suites (e.g. Stirling-PDF / Java) | Prism Composable Engine |
| :--- | :--- | :--- |
| **Runtime Stack** | Heavy Java Virtual Machine (Spring Boot, Tomcat) | Native Go 1.22+ Gateway + Fast Python Worker |
| **Idle Memory Footprint** | ~1 GB – 2.5 GB RAM | **< 50 MB RAM** |
| **Startup Latency** | 15 – 45 seconds | **< 1 second** |
| **Storage Architecture** | Temporary disk files, upload buffering | **Zero-disk in-memory streaming** |
| **Max Payload Size** | Typically 50 MB - 100 MB | **Up to 20 GiB (In-Memory Streaming)** |
| **Image to PDF Quality** | Cropped or unscaled | **Standard A4 Full-Page Canvas Fitting** |
| **Multi-Op Workflow** | Upload $\to$ Step 1 $\to$ Download $\to$ Re-upload | **Single-pass atomic pipeline execution** |
| **Catalog Paradigm** | 60+ isolated micro-tool buttons | **4 composable verbs + unified visual studio** |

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
