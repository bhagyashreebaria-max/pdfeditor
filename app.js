/**
 * Prism Document Studio & PDF Editor - Client Application Engine
 * ===============================================================
 * Powered by in-browser WebAssembly PDF processing (pdf-lib) with
 * automatic detection of local/cloud streaming backends.
 */

const state = {
  activeVerb: "compose",
  files: [], // Array of { file: File, doc: PDFDocument, name: string, isImage: boolean }
  pageSequence: [], // Array of { fileIdx: number, pageIdx: number, pageNum: number, rotation: 0, isBlank: false, previewLabel: string }
  processing: false,
  hasBackend: false,
};

// DOM References
const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("file-input");
const viewport = document.getElementById("viewport");
const pageStrip = document.getElementById("page-strip");
const loadedFilename = document.getElementById("loaded-filename");
const loadedMeta = document.getElementById("loaded-meta");
const btnClearFiles = document.getElementById("btn-clear-files");
const btnExecute = document.getElementById("btn-execute");
const btnExecLabel = document.getElementById("btn-exec-label");
const execSpinner = document.getElementById("exec-spinner");
const execMsg = document.getElementById("execution-msg");
const inspectOutput = document.getElementById("inspect-output");
const inspectContent = document.getElementById("inspect-content");
const verbTitle = document.getElementById("verb-panel-title");
const engineStatusText = document.getElementById("engine-status-text");

// Detect Backend vs Client-Only Mode
async function checkBackendAvailability() {
  try {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 1200);
    const resp = await fetch("/health", { signal: controller.signal });
    clearTimeout(timeoutId);
    if (resp.ok) {
      state.hasBackend = true;
      if (engineStatusText) {
        engineStatusText.textContent = "Backend Streaming Ready • Up to 20 GB";
      }
    }
  } catch (err) {
    state.hasBackend = false;
    if (engineStatusText) {
      engineStatusText.textContent = "Client In-Browser Engine • 100% Private";
    }
  }
}
checkBackendAvailability();

// Verb Navigation Handlers
document.querySelectorAll(".verb-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const verb = btn.getAttribute("data-verb");
    setActiveVerb(verb);
  });
});

function setActiveVerb(verb) {
  state.activeVerb = verb;
  document.querySelectorAll(".verb-btn").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-verb") === verb);
  });
  document.querySelectorAll(".verb-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `panel-${verb}`);
  });

  const titles = {
    compose: "Compose Parameters",
    transform: "Transform & Optimization",
    protect: "Security & Encryption",
    inspect: "Document Telemetry & Diff",
    pipeline: "Multi-Op Pipeline Recipe",
  };
  verbTitle.textContent = titles[verb] || "Configuration";

  if (verb !== "inspect") {
    inspectOutput.style.display = "none";
  }
}

const transformMode = document.getElementById("transform-mode");
const backendOnlyModes = ["auto_rename", "show_javascript", "compress", "grayscale", "adjust_colors", "overlay", "booklet", "to_single_page", "to_rtf", "to_xml", "to_text", "to_markdown", "to_json", "to_csv", "to_html", "to_docx", "to_xlsx", "to_pptx", "to_odt", "to_ods", "to_odp", "office_to_pdf", "text_to_pdf", "validate_signatures", "repair", "linearize", "to_images", "to_cbz", "from_cbz", "to_svg", "split_pages", "split_even_odd", "split_by_count", "split_by_size", "split_by_text", "extract_tables", "bookmarks", "remove_bookmarks", "annotate", "fill_form", "flatten_forms", "delete_pages", "rotate_pages", "normalize_rotation", "resize_pages", "insert_blank_pages", "extract_images", "remove_images", "extract_attachments", "remove_attachments", "flatten_annotations", "remove_annotations", "remove_blank_pages", "crop_to_content", "split_ranges", "extract_fonts", "extract_links", "add_page_labels", "clear_page_labels", "reverse_pages", "replace_text", "remove_links", "add_attachment", "add_links", "export_annotations"];
function updateTransformControls() {
  const metadataMode = transformMode.value === "metadata";
  const pageMode = ["extract_pages", "split_pages", "to_images", "to_svg"].includes(transformMode.value);
  const rasterMode = ["to_images", "grayscale"].includes(transformMode.value);
  const bookmarkMode = transformMode.value === "bookmarks";
  const annotationMode = transformMode.value === "annotate";
  const formFillMode = transformMode.value === "fill_form";
  const pageToolsMode = ["delete_pages", "rotate_pages", "normalize_rotation", "resize_pages", "insert_blank_pages"].includes(transformMode.value);
  const labelMode = transformMode.value === "add_page_labels";
  const cbzMode = ["to_cbz", "from_cbz"].includes(transformMode.value);
  const documentImport = ["office_to_pdf", "text_to_pdf"].includes(transformMode.value);
  document.getElementById("grp-compress-level").style.display = transformMode.value === "compress" ? "" : "none";
  document.getElementById("grp-color-adjust").style.display = transformMode.value === "adjust_colors" ? "" : "none";
  document.getElementById("grp-overlay-help").style.display = transformMode.value === "overlay" ? "" : "none";
  document.getElementById("grp-booklet-help").style.display = transformMode.value === "booklet" ? "" : "none";
  document.getElementById("grp-single-page-help").style.display = transformMode.value === "to_single_page" ? "" : "none";
  document.getElementById("grp-metadata-fields").style.display = metadataMode ? "" : "none";
  document.getElementById("grp-page-selection").style.display = pageMode ? "" : "none";
  document.getElementById("grp-raster-options").style.display = rasterMode ? "" : "none";
  document.getElementById("grp-cbz-file").style.display = transformMode.value === "from_cbz" ? "" : "none";
  document.getElementById("grp-document-file").style.display = documentImport ? "" : "none";
  document.getElementById("grp-cbz-dpi").style.display = cbzMode ? "" : "none";
  document.getElementById("grp-bookmarks").style.display = bookmarkMode ? "" : "none";
  document.getElementById("grp-annotations").style.display = annotationMode ? "" : "none";
  document.getElementById("grp-form-fields").style.display = formFillMode ? "" : "none";
  document.getElementById("grp-page-tools").style.display = pageToolsMode ? "" : "none";
  document.getElementById("grp-split-ranges").style.display = transformMode.value === "split_ranges" ? "" : "none";
  document.getElementById("grp-split-count").style.display = transformMode.value === "split_by_count" ? "" : "none";
  document.getElementById("grp-split-size").style.display = transformMode.value === "split_by_size" ? "" : "none";
  document.getElementById("grp-split-text").style.display = transformMode.value === "split_by_text" ? "" : "none";
  document.getElementById("grp-content-crop").style.display = transformMode.value === "crop_to_content" ? "" : "none";
  document.getElementById("grp-page-labels").style.display = labelMode ? "" : "none";
  document.getElementById("grp-replace-text").style.display = transformMode.value === "replace_text" ? "" : "none";
  document.getElementById("grp-attachment").style.display = transformMode.value === "add_attachment" ? "" : "none";
  document.getElementById("grp-links").style.display = transformMode.value === "add_links" ? "" : "none";
}
transformMode.addEventListener("change", updateTransformControls);
updateTransformControls();

const protectMode = document.getElementById("protect-mode");
function updateProtectControls() {
  const redactMode = protectMode.value === "redact";
  const regexRedactMode = protectMode.value === "regex_redact";
  const manualRedactMode = protectMode.value === "manual_redact";
  const passwordMode = ["encrypt", "decrypt", "sign"].includes(protectMode.value);
  const encryptMode = protectMode.value === "encrypt";
  const signMode = protectMode.value === "sign";
  document.getElementById("grp-password").style.display = passwordMode ? "" : "none";
  document.getElementById("grp-encryption-permissions").style.display = encryptMode ? "" : "none";
  document.getElementById("grp-sign-certificate").style.display = signMode ? "" : "none";
  document.getElementById("grp-redact-terms").style.display = redactMode ? "" : "none";
  document.getElementById("grp-redact-patterns").style.display = regexRedactMode ? "" : "none";
  document.getElementById("grp-redact-regions").style.display = manualRedactMode ? "" : "none";
  document.getElementById("protect-password").placeholder = signMode ? "Certificate password (if required)" : "Enter document password...";
  document.getElementById("protect-password-help").textContent = signMode
    ? "Password used to unlock the PKCS#12 certificate."
    : "Used as the encryption password or to unlock the source PDF.";
}
protectMode.addEventListener("change", updateProtectControls);
updateProtectControls();

// File Drag & Drop Handlers
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});

dropzone.addEventListener("dragleave", () => {
  dropzone.classList.remove("dragover");
});

dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
    handleLoadedFiles(Array.from(e.dataTransfer.files));
  }
});

fileInput.addEventListener("change", (e) => {
  if (e.target.files && e.target.files.length > 0) {
    handleLoadedFiles(Array.from(e.target.files));
  }
});

btnClearFiles.addEventListener("click", () => {
  state.files = [];
  state.pageSequence = [];
  fileInput.value = "";
  viewport.style.display = "none";
  dropzone.style.display = "flex";
  inspectOutput.style.display = "none";
  execMsg.textContent = "";
});

async function handleLoadedFiles(newFiles) {
  dropzone.style.display = "none";
  viewport.style.display = "flex";

  setBusy(true);
  execMsg.textContent = "Analyzing uploaded documents in browser memory...";

  try {
    for (const file of newFiles) {
      const isImg = file.type.startsWith("image/");
      const fileBytes = await file.arrayBuffer();

      let pdfDoc = null;
      let pCount = 1;

      if (!isImg) {
        try {
          if (typeof PDFLib !== "undefined") {
            pdfDoc = await PDFLib.PDFDocument.load(fileBytes, { ignoreEncryption: true });
            pCount = pdfDoc.getPageCount();
          }
        } catch (err) {
          console.warn("Could not load with PDFLib:", err);
        }
      }

      const fileObj = {
        file,
        bytes: fileBytes,
        name: file.name,
        size: file.size,
        isImage: isImg,
        pageCount: pCount,
        pdfDoc: pdfDoc
      };

      const fileIdx = state.files.length;
      state.files.push(fileObj);

      // Add pages to active sequencer
      for (let i = 1; i <= pCount; i++) {
        state.pageSequence.push({
          fileIdx: fileIdx,
          pageIdx: i - 1,
          pageNum: i,
          rotation: 0,
          isBlank: false,
          fileName: file.name,
          isImage: isImg
        });
      }
    }

    // Update Header Toolbar
    const primary = state.files[0];
    loadedFilename.textContent = primary.name + (state.files.length > 1 ? ` (+${state.files.length - 1} more)` : "");
    const totalKb = Math.round(state.files.reduce((acc, f) => acc + f.size, 0) / 1024);
    loadedMeta.textContent = `${state.pageSequence.length} pages • ${totalKb} KB total`;

    renderPageStrip();
    execMsg.textContent = `Loaded ${state.files.length} document(s) into workspace.`;
    execMsg.className = "exec-status success";

  } catch (err) {
    execMsg.textContent = `Error loading documents: ${err.message}`;
    execMsg.className = "exec-status error";
  } finally {
    setBusy(false);
  }
}

function renderPageStrip() {
  pageStrip.innerHTML = "";
  state.pageSequence.forEach((item, idx) => {
    const card = document.createElement("div");
    card.className = "page-card";

    const preview = document.createElement("div");
    preview.className = `page-preview ${item.isBlank ? "is-blank" : ""}`;
    preview.textContent = item.isBlank ? "[ Blank Sheet ]" : (item.isImage ? `[ Image ${item.pageNum} ]` : `Page ${item.pageNum}`);
    if (item.rotation > 0) {
      preview.style.transform = `rotate(${item.rotation}deg)`;
    }

    const footer = document.createElement("div");
    footer.className = "page-card-footer";

    const numSpan = document.createElement("span");
    numSpan.className = "page-num";
    numSpan.textContent = `P.${idx + 1}`;

    const actions = document.createElement("div");
    actions.className = "page-card-actions";

    // Rotate button
    const rotBtn = document.createElement("button");
    rotBtn.className = "btn-icon-mini";
    rotBtn.title = "Rotate 90° CW";
    rotBtn.setAttribute("aria-label", `Rotate page ${idx + 1} 90 degrees clockwise`);
    rotBtn.innerHTML = "↻";
    rotBtn.onclick = () => {
      item.rotation = (item.rotation + 90) % 360;
      renderPageStrip();
    };

    const moveEarlierBtn = document.createElement("button");
    moveEarlierBtn.className = "btn-icon-mini";
    moveEarlierBtn.title = "Move page earlier";
    moveEarlierBtn.setAttribute("aria-label", `Move page ${idx + 1} earlier`);
    moveEarlierBtn.innerHTML = "←";
    moveEarlierBtn.disabled = idx === 0;
    moveEarlierBtn.onclick = () => {
      [state.pageSequence[idx - 1], state.pageSequence[idx]] =
        [state.pageSequence[idx], state.pageSequence[idx - 1]];
      renderPageStrip();
    };

    const moveLaterBtn = document.createElement("button");
    moveLaterBtn.className = "btn-icon-mini";
    moveLaterBtn.title = "Move page later";
    moveLaterBtn.setAttribute("aria-label", `Move page ${idx + 1} later`);
    moveLaterBtn.innerHTML = "→";
    moveLaterBtn.disabled = idx === state.pageSequence.length - 1;
    moveLaterBtn.onclick = () => {
      [state.pageSequence[idx], state.pageSequence[idx + 1]] =
        [state.pageSequence[idx + 1], state.pageSequence[idx]];
      renderPageStrip();
    };

    const duplicateBtn = document.createElement("button");
    duplicateBtn.className = "btn-icon-mini";
    duplicateBtn.title = "Duplicate page";
    duplicateBtn.setAttribute("aria-label", `Duplicate page ${idx + 1}`);
    duplicateBtn.innerHTML = "+";
    duplicateBtn.onclick = () => {
      state.pageSequence.splice(idx + 1, 0, { ...item });
      renderPageStrip();
      loadedMeta.textContent = `${state.pageSequence.length} pages`;
    };

    // Delete button
    const delBtn = document.createElement("button");
    delBtn.className = "btn-icon-mini del";
    delBtn.title = "Remove Page";
    delBtn.setAttribute("aria-label", `Remove page ${idx + 1}`);
    delBtn.innerHTML = "✕";
    delBtn.onclick = () => {
      state.pageSequence.splice(idx, 1);
      renderPageStrip();
      loadedMeta.textContent = `${state.pageSequence.length} pages`;
    };

    actions.appendChild(rotBtn);
    actions.appendChild(moveEarlierBtn);
    actions.appendChild(moveLaterBtn);
    actions.appendChild(duplicateBtn);
    actions.appendChild(delBtn);
    footer.appendChild(numSpan);
    footer.appendChild(actions);

    card.appendChild(preview);
    card.appendChild(footer);
    pageStrip.appendChild(card);
  });
}

// Quick Strip Action Buttons
document.getElementById("chip-rot-cw").addEventListener("click", () => {
  state.pageSequence.forEach((p) => {
    p.rotation = (p.rotation + 90) % 360;
  });
  renderPageStrip();
});

document.getElementById("chip-reverse").addEventListener("click", () => {
  state.pageSequence.reverse();
  renderPageStrip();
});

document.getElementById("chip-insert-blank").addEventListener("click", () => {
  state.pageSequence.push({
    fileIdx: -1,
    pageIdx: -1,
    pageNum: 0,
    rotation: 0,
    isBlank: true,
    fileName: "blank",
    isImage: false
  });
  renderPageStrip();
  loadedMeta.textContent = `${state.pageSequence.length} pages`;
});

// Primary Execution Handler
btnExecute.addEventListener("click", async () => {
  const cbzImport = state.activeVerb === "transform" && transformMode.value === "from_cbz";
  const cbzArchive = document.getElementById("transform-cbz-file").files[0];
  const documentImport = state.activeVerb === "transform" && ["office_to_pdf", "text_to_pdf"].includes(transformMode.value);
  const documentFiles = document.getElementById("transform-document-files").files;
  const batchEnabled = state.activeVerb === "transform" && document.getElementById("transform-batch-enabled").checked;
  if (state.files.length === 0 && !(cbzImport && cbzArchive) && !(documentImport && documentFiles.length)) {
    execMsg.textContent = "Please select or drop documents first.";
    execMsg.className = "exec-status error";
    return;
  }
  if (cbzImport && !cbzArchive) {
    execMsg.textContent = "Select a CBZ archive to convert.";
    execMsg.className = "exec-status error";
    return;
  }
  if (documentImport && !documentFiles.length) {
    execMsg.textContent = "Select a document file to convert.";
    execMsg.className = "exec-status error";
    return;
  }
  if (state.activeVerb === "transform" && transformMode.value === "overlay"
    && (state.files.length !== 2 || state.files.some((file) => file.isImage))) {
    execMsg.textContent = "Overlay needs exactly two PDF files.";
    execMsg.className = "exec-status error";
    return;
  }

  setBusy(true);
  execMsg.textContent = "Executing document pipeline in browser memory...";
  execMsg.className = "exec-status";

  const startTime = performance.now();
  try {
    if (state.activeVerb === "compose" && !state.pageSequence.some((page) => !page.isBlank)) {
      throw new Error("Keep at least one source page in the sequence before exporting.");
    }
    if (state.activeVerb === "protect" && !state.hasBackend) {
      throw new Error("Protect operations require the local processing engine. Start the desktop app or connect to its backend.");
    }
    if (state.activeVerb === "pipeline" && !state.hasBackend) {
      throw new Error("Pipeline execution requires the local processing engine. Start the desktop app or connect to its backend.");
    }
    if (state.activeVerb === "compose" && document.getElementById("compose-qr-text").value.trim()) {
      if (!state.hasBackend) {
        throw new Error("QR code stamping requires the local processing engine. Start the desktop app or connect to its backend.");
      }
      if (document.getElementById("compose-image-stamp").files[0]) {
        throw new Error("Choose either an image stamp or a QR code stamp.");
      }
    }
    if (state.activeVerb === "transform" && backendOnlyModes.includes(transformMode.value) && !state.hasBackend) {
      throw new Error(`${transformMode.options[transformMode.selectedIndex].text} requires the local processing engine. Start the desktop app or connect to its backend.`);
    }
    if (batchEnabled && !state.hasBackend) {
      throw new Error("Batch processing requires the local processing engine. Start the desktop app or connect to its backend.");
    }
    // 1. If backend exists, we can route heavy multi-GB jobs to backend
    if (state.hasBackend) {
      await executeViaBackend(startTime);
    } else {
      // 2. High-speed In-Browser Client-Side Engine (pdf-lib)
      await executeClientSide(startTime);
    }
  } catch (err) {
    console.error("Execution error:", err);
    // Fallback to client-side engine if backend fails
    if (state.hasBackend && state.activeVerb !== "protect" && !batchEnabled
      && !(state.activeVerb === "transform" && backendOnlyModes.includes(transformMode.value))) {
      console.log("Backend failed, attempting fallback to client-side engine...");
      try {
        await executeClientSide(startTime);
        return;
      } catch (clientErr) {
        execMsg.textContent = `Error: ${clientErr.message}`;
        execMsg.className = "exec-status error";
      }
    } else {
      execMsg.textContent = `Error: ${err.message}`;
      execMsg.className = "exec-status error";
    }
  } finally {
    setBusy(false);
  }
});

/**
 * High-Speed In-Browser Client-Side PDF Engine
 */
async function executeClientSide(startTime) {
  if (state.activeVerb === "protect") {
    throw new Error("Protect operations require the local processing engine. Start the desktop app or connect to its backend.");
  }
  if (state.activeVerb === "transform" && transformMode.value === "split_pages") {
    throw new Error("Splitting pages into a ZIP requires the local processing engine. Start the desktop app or connect to its backend.");
  }
  if (state.activeVerb === "transform" && transformMode.value === "bookmarks") {
    throw new Error("Adding PDF bookmarks requires the local processing engine. Start the desktop app or connect to its backend.");
  }
  if (state.activeVerb === "transform" && transformMode.value === "annotate") {
    throw new Error("Text annotations require the local processing engine. Start the desktop app or connect to its backend.");
  }
  if (state.activeVerb === "transform" && ["fill_form", "flatten_forms"].includes(transformMode.value)) {
    throw new Error("PDF form workflows require the local processing engine. Start the desktop app or connect to its backend.");
  }
  if (state.activeVerb === "transform" && backendOnlyModes.includes(transformMode.value)) {
    throw new Error(`${transformMode.options[transformMode.selectedIndex].text} requires the local processing engine. Start the desktop app or connect to its backend.`);
  }
  if (state.activeVerb === "transform" && ["compress", "grayscale", "to_text", "to_markdown", "linearize", "to_images"].includes(transformMode.value)) {
    throw new Error("This transformation requires the local processing engine. Start the desktop app or connect to its backend.");
  }
  if (typeof PDFLib === "undefined") {
    throw new Error("Client PDF library not loaded. Please check your internet connection.");
  }

  const { PDFDocument, StandardFonts, rgb, degrees } = PDFLib;

  if (state.activeVerb === "inspect") {
    // Telemetry Report
    const primary = state.files[0];
    const report = {
      engine: "Prism Client-Side WASM Engine",
      total_files: state.files.length,
      primary_filename: primary.name,
      page_count: state.pageSequence.length,
      files: state.files.map(f => ({
        name: f.name,
        size_bytes: f.size,
        type: f.isImage ? "image" : "pdf"
      })),
      canvas_standard: document.getElementById("compose-target-size").value || "original",
      privacy: "100% In-Browser Local Memory — Zero Network Transfers"
    };

    inspectContent.textContent = JSON.stringify(report, null, 2);
    inspectOutput.style.display = "block";
    const elapsed = Math.round(performance.now() - startTime);
    execMsg.textContent = `Telemetry inspection completed in ${elapsed} ms.`;
    execMsg.className = "exec-status success";
    return;
  }

  if (state.activeVerb === "transform" && transformMode.value === "extract_pages") {
    const source = state.files[0];
    if (!source || source.isImage || !source.pdfDoc) throw new Error("Page extraction requires a readable PDF.");
    const pageCount = source.pdfDoc.getPageCount();
    const expression = document.getElementById("transform-page-selection").value.trim();
    const selectedPages = [];
    if (!expression) {
      for (let page = 1; page <= pageCount; page++) selectedPages.push(page);
    } else {
      for (const token of expression.split(",").map((part) => part.trim()).filter(Boolean)) {
        const range = token.match(/^(\d+)\s*-\s*(\d+)$/);
        if (range) {
          const first = Number(range[1]);
          const last = Number(range[2]);
          if (first < 1 || last < first || last > pageCount) throw new Error(`Invalid page range: ${token}`);
          for (let page = first; page <= last; page++) selectedPages.push(page);
        } else if (/^\d+$/.test(token)) {
          const page = Number(token);
          if (page < 1 || page > pageCount) throw new Error(`Page ${page} is outside this document.`);
          selectedPages.push(page);
        } else {
          throw new Error(`Invalid page selection: ${token}`);
        }
      }
    }
    if (!selectedPages.length) throw new Error("Select at least one page to extract.");
    const output = await PDFDocument.create();
    const copiedPages = await output.copyPages(source.pdfDoc, selectedPages.map((page) => page - 1));
    copiedPages.forEach((page) => output.addPage(page));
    const blob = new Blob([await output.save()], { type: "application/pdf" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "extracted_pages.pdf";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    execMsg.textContent = `Extracted ${selectedPages.length} page(s).`;
    execMsg.className = "exec-status success";
    return;
  }

  if (state.activeVerb === "transform" && transformMode.value === "metadata") {
    const source = state.files[0];
    if (!source || source.isImage) {
      throw new Error("Metadata editing requires a PDF document.");
    }
    const metadataDoc = await PDFDocument.load(source.bytes);
    const fields = {
      title: "metadata-title",
      author: "metadata-author",
      subject: "metadata-subject",
      keywords: "metadata-keywords",
      creator: "metadata-creator",
    };
    const updates = Object.entries(fields)
      .map(([key, id]) => [key, document.getElementById(id).value.trim()])
      .filter(([, value]) => value);
    if (updates.length === 0) {
      throw new Error("Enter at least one metadata field to update.");
    }
    for (const [key, value] of updates) {
      if (value.length > 512) throw new Error("Metadata values must be 512 characters or fewer.");
      const setter = { title: "setTitle", author: "setAuthor", subject: "setSubject", keywords: "setKeywords", creator: "setCreator" }[key];
      metadataDoc[setter](key === "keywords" ? value.split(",").map((keyword) => keyword.trim()).filter(Boolean) : value);
    }
    const outBytes = await metadataDoc.save();
    const blob = new Blob([outBytes], { type: "application/pdf" });
    const downloadUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = downloadUrl;
    a.download = "metadata_updated.pdf";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(downloadUrl);
    execMsg.textContent = `Metadata updated (${Math.round(blob.size / 1024)} KB).`;
    execMsg.className = "exec-status success";
    return;
  }

  // Create new destination PDF document
  const outDoc = await PDFDocument.create();
  const font = await outDoc.embedFont(StandardFonts.Helvetica);

  // A4 Standard Dimensions in points: 595.28 x 841.89
  const A4_WIDTH = 595.28;
  const A4_HEIGHT = 841.89;
  const targetSize = document.getElementById("compose-target-size").value;

  // Process each page in active sequence
  for (const item of state.pageSequence) {
    if (item.isBlank) {
      // Add blank A4 sheet
      outDoc.addPage([A4_WIDTH, A4_HEIGHT]);
      continue;
    }

    const fileItem = state.files[item.fileIdx];
    if (!fileItem) continue;

    if (fileItem.isImage) {
      // Convert Image to standard A4 sheet with visual full-page fit
      let embeddedImg = null;
      if (fileItem.file.type.includes("png")) {
        embeddedImg = await outDoc.embedPng(fileItem.bytes);
      } else {
        embeddedImg = await outDoc.embedJpg(fileItem.bytes);
      }

      const imgWidth = embeddedImg.width;
      const imgHeight = embeddedImg.height;
      const isLandscape = imgWidth > imgHeight;

      // Fit inside A4 sheet canvas
      const sheetW = isLandscape ? A4_HEIGHT : A4_WIDTH;
      const sheetH = isLandscape ? A4_WIDTH : A4_HEIGHT;

      const page = outDoc.addPage([sheetW, sheetH]);

      // Calculate aspect-ratio preserving dimensions
      const scale = Math.min(sheetW / imgWidth, sheetH / imgHeight);
      const drawW = imgWidth * scale;
      const drawH = imgHeight * scale;
      const posX = (sheetW - drawW) / 2;
      const posY = (sheetH - drawH) / 2;

      page.drawImage(embeddedImg, {
        x: posX,
        y: posY,
        width: drawW,
        height: drawH,
      });

      if (item.rotation > 0) {
        page.setRotation(degrees(item.rotation));
      }

    } else {
      // PDF page copy
      let srcDoc = fileItem.pdfDoc;
      if (!srcDoc) {
        srcDoc = await PDFDocument.load(fileItem.bytes, { ignoreEncryption: true });
        fileItem.pdfDoc = srcDoc;
      }

      const [copiedPage] = await outDoc.copyPages(srcDoc, [item.pageIdx]);
      if (item.rotation > 0) {
        const curRot = copiedPage.getRotation().angle || 0;
        copiedPage.setRotation(degrees((curRot + item.rotation) % 360));
      }
      outDoc.addPage(copiedPage);
    }
  }

  const batesEnabled = state.activeVerb === "compose" && document.getElementById("compose-bates-enabled").checked;
  if (state.activeVerb === "compose") {
    const cropMargin = Number(document.getElementById("compose-crop-margin").value || 0);
    if (!Number.isFinite(cropMargin) || cropMargin < 0) {
      throw new Error("Crop margin must be a non-negative number of points.");
    }
    if (cropMargin > 0) {
      for (const page of outDoc.getPages()) {
        const crop = page.getCropBox();
        if (cropMargin * 2 >= crop.width || cropMargin * 2 >= crop.height) {
          throw new Error("Crop margin must leave a positive page width and height.");
        }
        page.setCropBox(
          crop.x + cropMargin,
          crop.y + cropMargin,
          crop.width - cropMargin * 2,
          crop.height - cropMargin * 2,
        );
      }
    }

    const totalPages = outDoc.getPageCount();
    for (let index = 0; index < totalPages; index++) {
      const page = outDoc.getPage(index);
      const crop = page.getCropBox();
      for (const placement of ["header", "footer"]) {
        const template = document.getElementById(`compose-${placement}-text`).value.trim();
        if (!template) continue;
        const text = template.replace(/\{page\}/g, String(index + 1)).replace(/\{pages\}/g, String(totalPages));
        if (text.length > 512) throw new Error(`${placement} text must be 512 characters or fewer.`);
        const alignment = document.getElementById(`compose-${placement}-align`).value;
        const textWidth = font.widthOfTextAtSize(text, 9);
        if (textWidth > crop.width - 36) throw new Error(`${placement} text does not fit within the page width.`);
        const x = alignment === "center" ? crop.x + (crop.width - textWidth) / 2
          : alignment === "right" ? crop.x + crop.width - textWidth - 18 : crop.x + 18;
        page.drawText(text, {
          x,
          y: placement === "header" ? crop.y + crop.height - 24 : crop.y + 16,
          size: 9,
          font,
          color: rgb(0.25, 0.28, 0.32),
        });
      }
    }
  }

  if (state.activeVerb === "compose") {
    const watermarkText = document.getElementById("compose-watermark").value.trim();
    const textStamp = document.getElementById("compose-text-stamp").value.trim();
    const textStampAnchor = document.getElementById("compose-text-stamp-anchor").value;
    const textStampSize = Number(document.getElementById("compose-text-stamp-size").value || 16);
    const textStampColor = document.getElementById("compose-text-stamp-color").value;
    const imageStampFile = document.getElementById("compose-image-stamp").files[0];
    if (state.activeVerb === "compose" && document.getElementById("compose-page-background-enabled").checked && !state.hasBackend) {
      throw new Error("Page background painting requires the local processing engine. Start the desktop app or connect to its backend.");
    }
    if (textStamp && (textStamp.length > 256 || textStampSize < 6 || textStampSize > 96)) {
      throw new Error("Custom stamp text must be at most 256 characters and font size must be 6-96.");
    }
    if (imageStampFile && (!["image/png", "image/jpeg"].includes(imageStampFile.type) || imageStampFile.size > 10 * 1024 * 1024)) {
      throw new Error("Image stamp must be a PNG/JPEG file no larger than 10 MiB.");
    }
    const imageStampWidthPercent = Number(document.getElementById("compose-image-stamp-width").value || 20);
    if (imageStampFile && (imageStampWidthPercent < 5 || imageStampWidthPercent > 80)) {
      throw new Error("Image stamp width must be between 5% and 80% of page width.");
    }
    const batesStart = Number(document.getElementById("compose-bates-start").value || 1);
    const batesDigits = Number(document.getElementById("compose-bates-digits").value || 6);
    if (batesEnabled && (!Number.isInteger(batesStart) || batesStart < 0 || batesStart > 999999999999
      || !Number.isInteger(batesDigits) || batesDigits < 1 || batesDigits > 12)) {
      throw new Error("Bates start must be 0-999999999999 and digit count must be 1-12.");
    }
    let embeddedImageStamp = null;
    if (imageStampFile) {
      const imageBytes = await imageStampFile.arrayBuffer();
      embeddedImageStamp = imageStampFile.type === "image/png"
        ? await outDoc.embedPng(imageBytes) : await outDoc.embedJpg(imageBytes);
    }
    const addPageNumbers = document.getElementById("compose-page-numbers").checked;
    const outputPages = outDoc.getPages();
    outputPages.forEach((page, index) => {
      const { width, height } = page.getSize();
      if (watermarkText) {
        const fontSize = Math.min(32, Math.max(12, width / 18));
        const watermarkWidth = font.widthOfTextAtSize(watermarkText, fontSize);
        page.drawText(watermarkText, {
          x: Math.max(18, (width - watermarkWidth) / 2),
          y: height / 2,
          size: fontSize,
          font,
          color: rgb(0.45, 0.48, 0.54),
          opacity: 0.18,
        });
      }
      if (textStamp) {
        const stampFontSize = textStampSize;
        const stampWidth = font.widthOfTextAtSize(textStamp, stampFontSize);
        const [red, green, blue] = textStampColor.match(/[0-9a-f]{2}/gi).map((part) => parseInt(part, 16) / 255);
        const x = textStampAnchor.endsWith("left") ? 18
          : textStampAnchor === "center" ? Math.max(18, (width - stampWidth) / 2)
            : Math.max(18, width - stampWidth - 18);
        const y = textStampAnchor.startsWith("top") ? height - 24
          : textStampAnchor === "center" ? height / 2 : 24;
        page.drawText(textStamp, {
          x, y, size: stampFontSize, font,
          color: rgb(red, green, blue), opacity: 0.8,
        });
      }
      if (embeddedImageStamp) {
        let stampWidth = width * imageStampWidthPercent / 100;
        let stampHeight = stampWidth * embeddedImageStamp.height / embeddedImageStamp.width;
        if (stampHeight > height - 36) {
          stampHeight = height - 36;
          stampWidth = stampHeight * embeddedImageStamp.width / embeddedImageStamp.height;
        }
        const anchor = document.getElementById("compose-image-stamp-anchor").value;
        const x = anchor.endsWith("left") ? 18
          : anchor === "center" ? (width - stampWidth) / 2 : width - stampWidth - 18;
        const y = anchor.startsWith("top") ? height - stampHeight - 18
          : anchor === "center" ? (height - stampHeight) / 2 : 18;
        page.drawImage(embeddedImageStamp, { x, y, width: stampWidth, height: stampHeight, opacity: 0.8 });
      }
      if (addPageNumbers) {
        const label = `${index + 1} / ${outputPages.length}`;
        const fontSize = 9;
        const labelWidth = font.widthOfTextAtSize(label, fontSize);
        page.drawText(label, {
          x: Math.max(12, width - labelWidth - 18),
          y: 16,
          size: fontSize,
          font,
          color: rgb(0.35, 0.38, 0.43),
        });
      }
    });
  }

  // Handle Protection (Password Encryption)
  if (state.activeVerb === "protect") {
    const mode = document.getElementById("protect-mode").value;
    const pw = document.getElementById("protect-password").value;
    if (mode === "encrypt" && pw) {
      if (typeof outDoc.encrypt === "function") {
        await outDoc.encrypt({ userPassword: pw, ownerPassword: pw });
      }
    }
  }

  // Generate PDF Bytes
  let finalDoc = outDoc;
  if (state.activeVerb === "compose") {
    const nup = Number(document.getElementById("compose-nup").value);
    if (![1, 2, 4].includes(nup)) throw new Error("Choose a 1-up, 2-up, or 4-up page layout.");
    if (nup > 1) {
      const embeddedPages = await outDoc.embedPdf(await outDoc.save());
      const layoutDoc = await PDFDocument.create();
      const sheetWidth = nup === 2 ? 841.89 : 595.28;
      const sheetHeight = nup === 2 ? 595.28 : 841.89;
      const columns = 2;
      const rows = nup / columns;
      const cellWidth = sheetWidth / columns;
      const cellHeight = sheetHeight / rows;
      for (let start = 0; start < embeddedPages.length; start += nup) {
        const sheet = layoutDoc.addPage([sheetWidth, sheetHeight]);
        for (let offset = 0; offset < nup && start + offset < embeddedPages.length; offset++) {
          const column = offset % columns;
          const row = Math.floor(offset / columns);
          const inset = 8;
          const maxWidth = cellWidth - inset * 2;
          const maxHeight = cellHeight - inset * 2;
          const scale = Math.min(maxWidth / embeddedPages[start + offset].width, maxHeight / embeddedPages[start + offset].height);
          const width = embeddedPages[start + offset].width * scale;
          const height = embeddedPages[start + offset].height * scale;
          sheet.drawPage(embeddedPages[start + offset], {
            x: column * cellWidth + (cellWidth - width) / 2,
            y: sheetHeight - (row + 1) * cellHeight + (cellHeight - height) / 2,
            width,
            height,
          });
        }
      }
      finalDoc = layoutDoc;
    }
    if (document.getElementById("compose-page-border-enabled").checked) {
      const borderColor = document.getElementById("compose-page-border-color").value;
      const [red, green, blue] = borderColor.match(/[0-9a-f]{2}/gi).map((part) => parseInt(part, 16) / 255);
      const borderWidth = Number(document.getElementById("compose-page-border-width").value || 1);
      if (borderWidth < 0.25 || borderWidth > 20) throw new Error("Page border width must be 0.25-20 points.");
      finalDoc.getPages().forEach((page) => {
        const { width, height } = page.getSize();
        page.drawRectangle({
          x: borderWidth / 2, y: borderWidth / 2,
          width: width - borderWidth, height: height - borderWidth,
          borderColor: rgb(red, green, blue), borderWidth,
        });
      });
    }
    if (batesEnabled) {
      const selection = document.getElementById("compose-bates-pages").value.trim();
      const tokens = selection ? selection.split(",").map((token) => token.trim()) : [];
      if (tokens.some((token) => !/^\d+(?:\s*-\s*\d+)?$/.test(token))) {
        throw new Error("Bates page selection must use page numbers and ranges, e.g. 1-10, 15.");
      }
      const pageCount = finalDoc.getPageCount();
      const ranges = tokens.map((token) => token.split("-").map((part) => Number(part.trim())));
      if (ranges.some(([first, last = first]) => first < 1 || last < first || last > pageCount)) {
        throw new Error(`Bates pages must be between 1 and ${pageCount}.`);
      }
      const prefix = document.getElementById("compose-bates-prefix").value;
      const suffix = document.getElementById("compose-bates-suffix").value;
      if (prefix.length > 64 || suffix.length > 64) throw new Error("Bates prefix and suffix are limited to 64 characters.");
      finalDoc.getPages().forEach((page, index) => {
        const included = !ranges.length || ranges.some(([first, last = first]) => index + 1 >= first && index + 1 <= last);
        if (!included) return;
        const label = `${prefix}${String(batesStart + index).padStart(batesDigits, "0")}${suffix}`;
        const { width } = page.getSize();
        const labelWidth = font.widthOfTextAtSize(label, 9);
        page.drawText(label, {
          x: Math.max(18, width - labelWidth - 18), y: 30, size: 9, font,
          color: rgb(0.2, 0.2, 0.2),
        });
      });
    }
  }
  const outBytes = await finalDoc.save();
  const blob = new Blob([outBytes], { type: "application/pdf" });
  const elapsed = Math.round(performance.now() - startTime);

  // Trigger Download
  const downloadUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = downloadUrl;
  a.download = `prism_${Date.now()}.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(downloadUrl);

  execMsg.textContent = `Export complete (${Math.round(blob.size / 1024)} KB) in ${elapsed} ms!`;
  execMsg.className = "exec-status success";
}

/**
 * Backend Execution for 20 GB multi-gigabyte jobs
 */
async function executeViaBackend(startTime) {
  const formData = new FormData();
  const cbzImport = state.activeVerb === "transform" && transformMode.value === "from_cbz";
  const documentImport = state.activeVerb === "transform" && ["office_to_pdf", "text_to_pdf"].includes(transformMode.value);
  const batchEnabled = state.activeVerb === "transform" && document.getElementById("transform-batch-enabled").checked;
  if (cbzImport) {
    formData.append("files", document.getElementById("transform-cbz-file").files[0]);
  } else if (documentImport) {
    const selectedFiles = document.getElementById("transform-document-files").files;
    const fileCount = batchEnabled ? selectedFiles.length : Math.min(selectedFiles.length, 1);
    for (let index = 0; index < fileCount; index += 1) formData.append("files", selectedFiles[index]);
  } else {
    state.files.forEach((f) => formData.append("files", f.file));
  }

  let endpoint = "/api/v1/compose";
  if (state.activeVerb === "pipeline") {
    endpoint = "/api/v1/pipeline";
    formData.append("recipe", JSON.stringify([
      { verb: "compose", options: { target_size: "a4" } },
      { verb: "transform", options: { mode: "compress", level: "lossless" } },
      { verb: "protect", options: { mode: "sanitize" } },
    ]));
  } else if (state.activeVerb === "compose") {
    const rotMap = {};
    const filePageOffsets = [];
    let pageOffset = 0;
    for (const file of state.files) {
      filePageOffsets.push(pageOffset);
      pageOffset += file.pageCount;
    }
    let outputPage = 0;
    let blankCount = 0;
    const pageSelection = [];
    const insertBlanks = [];
    state.pageSequence.forEach((p) => {
      if (p.isBlank) {
        insertBlanks.push(outputPage);
        blankCount += 1;
        return;
      }
      pageSelection.push(filePageOffsets[p.fileIdx] + p.pageIdx + 1);
      outputPage += 1;
      if (p.rotation > 0) rotMap[outputPage + blankCount] = p.rotation;
    });
    const plan = {
      page_selection: pageSelection,
      insert_blanks: insertBlanks.length ? insertBlanks : undefined,
      rotation: Object.keys(rotMap).length > 0 ? rotMap : undefined,
      target_size: document.getElementById("compose-target-size").value || undefined,
      watermark: document.getElementById("compose-watermark").value.trim()
        ? { text: document.getElementById("compose-watermark").value.trim() }
        : undefined,
      page_numbers: document.getElementById("compose-page-numbers").checked,
      nup: Number(document.getElementById("compose-nup").value),
      header_text: document.getElementById("compose-header-text").value.trim() || undefined,
      header_align: document.getElementById("compose-header-align").value,
      footer_text: document.getElementById("compose-footer-text").value.trim() || undefined,
      footer_align: document.getElementById("compose-footer-align").value,
      crop_margins: Number(document.getElementById("compose-crop-margin").value || 0) > 0
        ? Array(4).fill(Number(document.getElementById("compose-crop-margin").value))
        : undefined,
      text_stamp: document.getElementById("compose-text-stamp").value.trim()
        ? {
          text: document.getElementById("compose-text-stamp").value.trim(),
          anchor: document.getElementById("compose-text-stamp-anchor").value,
          font_size: Number(document.getElementById("compose-text-stamp-size").value || 16),
          color: document.getElementById("compose-text-stamp-color").value,
        } : undefined,
      image_stamp: document.getElementById("compose-image-stamp").files[0]
        ? {
          anchor: document.getElementById("compose-image-stamp-anchor").value,
          width_percent: Number(document.getElementById("compose-image-stamp-width").value || 20),
        } : undefined,
      qr_stamp: document.getElementById("compose-qr-text").value.trim()
        ? {
          text: document.getElementById("compose-qr-text").value,
          anchor: document.getElementById("compose-qr-anchor").value,
          width_percent: Number(document.getElementById("compose-qr-width").value || 18),
        } : undefined,
      page_background: document.getElementById("compose-page-background-enabled").checked
        ? { color: document.getElementById("compose-page-background").value } : undefined,
      page_border: document.getElementById("compose-page-border-enabled").checked
        ? {
          color: document.getElementById("compose-page-border-color").value,
          width: Number(document.getElementById("compose-page-border-width").value || 1),
        } : undefined,
      bates_number: document.getElementById("compose-bates-enabled").checked
        ? {
          prefix: document.getElementById("compose-bates-prefix").value,
          suffix: document.getElementById("compose-bates-suffix").value,
          start: Number(document.getElementById("compose-bates-start").value || 1),
          digits: Number(document.getElementById("compose-bates-digits").value || 6),
          page_selection: document.getElementById("compose-bates-pages").value.trim() || undefined,
        } : undefined,
    };
    const imageStampFile = document.getElementById("compose-image-stamp").files[0];
    if (imageStampFile) formData.append("stamp_image", imageStampFile);
    formData.append("plan", JSON.stringify(plan));
  } else if (state.activeVerb === "transform") {
    endpoint = batchEnabled ? "/api/v1/batch" : "/api/v1/transform";
    const mode = transformMode.value;
    const level = document.getElementById("compress-level").value;
    const options = { mode, level };
    if (mode === "metadata") {
      for (const key of ["title", "author", "subject", "keywords", "creator"]) {
        const value = document.getElementById(`metadata-${key}`).value.trim();
        if (value) options[key] = value;
      }
      if (mode === "adjust_colors") {
        options.brightness = Number(document.getElementById("transform-brightness").value);
        options.contrast = Number(document.getElementById("transform-contrast").value);
        options.saturation = Number(document.getElementById("transform-saturation").value);
        options.dpi = Number(document.getElementById("transform-color-dpi").value);
      }
    }
    if (mode === "extract_pages" || mode === "to_images" || mode === "to_svg") {
      options.page_selection = document.getElementById("transform-page-selection").value.trim();
    }
    if (mode === "to_images" || mode === "grayscale") {
      options.dpi = Number(document.getElementById("transform-dpi").value || 150);
      if (mode === "to_images") options.image_format = document.getElementById("transform-image-format").value;
    }
    if (mode === "to_cbz" || mode === "from_cbz") {
      options.dpi = Number(document.getElementById("transform-cbz-dpi").value || 150);
      if (!Number.isInteger(options.dpi) || options.dpi < 36 || options.dpi > 300) {
        throw new Error("Comic archive resolution must be a whole number between 36 and 300 DPI.");
      }
    }
    if (mode === "bookmarks") {
      const rows = document.getElementById("transform-bookmarks").value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
      if (!rows.length) throw new Error("Add at least one bookmark entry.");
      options.bookmarks = rows.map((row) => {
        const [title, page, level] = row.split("|").map((part) => part.trim());
        if (!title || !/^\d+$/.test(page || "") || (level && !/^[1-3]$/.test(level))) {
          throw new Error(`Invalid bookmark row: ${row}`);
        }
        return { title, page: Number(page), level: level ? Number(level) : 1 };
      });
    }
    if (mode === "annotate") {
      const terms = document.getElementById("transform-annotation-terms").value
        .split(",").map((term) => term.trim()).filter(Boolean);
      if (!terms.length) throw new Error("Enter at least one text term to annotate.");
      options.annotation_type = document.getElementById("transform-annotation-type").value;
      options.search_terms = terms;
      options.note_text = document.getElementById("transform-annotation-note").value.trim();
    }
    if (mode === "fill_form") {
      try {
        options.fields = JSON.parse(document.getElementById("transform-form-fields").value);
      } catch {
        throw new Error("Enter field values as a valid JSON object.");
      }
      if (!options.fields || Array.isArray(options.fields) || typeof options.fields !== "object") {
        throw new Error("Form field values must be a JSON object keyed by exact field name.");
      }
    }
    if (mode === "delete_pages" || mode === "rotate_pages") {
      options.page_selection = document.getElementById("transform-page-tools-selection").value.trim();
      if (!options.page_selection) throw new Error("Enter at least one page number or range.");
      if (mode === "rotate_pages") options.angle = Number(document.getElementById("transform-page-angle").value);
    }
    if (mode === "resize_pages") {
      options.page_size = document.getElementById("transform-page-size").value;
    }
    if (mode === "insert_blank_pages") {
      const positions = document.getElementById("transform-blank-positions").value
        .split(",").map((part) => part.trim()).filter(Boolean);
      if (!positions.length || positions.some((position) => !/^\d+$/.test(position))) {
        throw new Error("Enter comma-separated insertion boundaries, such as 0, 2, 5.");
      }
      options.after_pages = positions.map(Number);
    }
    if (mode === "split_ranges") {
      options.ranges = document.getElementById("transform-split-ranges").value
        .split(/\r?\n/).map((range) => range.trim()).filter(Boolean);
      if (!options.ranges.length) throw new Error("Enter at least one page range, one per line.");
    }
    if (mode === "split_by_count") {
      options.pages_per_file = Number(document.getElementById("transform-pages-per-file").value);
      if (!Number.isInteger(options.pages_per_file) || options.pages_per_file < 1) {
        throw new Error("Pages per output PDF must be a positive whole number.");
      }
    }
    if (mode === "split_by_size") {
      options.max_size_mb = Number(document.getElementById("transform-max-size-mb").value);
      if (!Number.isInteger(options.max_size_mb) || options.max_size_mb < 1) {
        throw new Error("Maximum output size must be a positive whole number of MiB.");
      }
    }
    if (mode === "split_by_text") {
      options.marker_text = document.getElementById("transform-section-divider").value.trim();
      if (!options.marker_text) throw new Error("Enter selectable text that marks each new section.");
    }
    if (mode === "crop_to_content") {
      options.margin = Number(document.getElementById("transform-content-margin").value || 0);
    }
    if (mode === "add_page_labels") {
      options.label_style = document.getElementById("transform-label-style").value;
      options.label_prefix = document.getElementById("transform-label-prefix").value.trim();
      options.first_page_number = Number(document.getElementById("transform-label-start").value || 1);
    }
    if (mode === "replace_text") {
      options.search_terms = document.getElementById("transform-replace-terms").value
        .split(",").map((term) => term.trim()).filter(Boolean);
      if (!options.search_terms.length) throw new Error("Enter at least one text term to replace.");
      options.replacement_text = document.getElementById("transform-replacement").value;
    }
    if (mode === "add_attachment") {
      const attachment = document.getElementById("transform-attachment-file").files[0];
      if (!attachment || attachment.size > 10 * 1024 * 1024) {
        throw new Error("Select a non-empty attachment file no larger than 10 MiB.");
      }
      formData.append("attachment", attachment);
    }
    if (mode === "add_links") {
      try {
        options.links = JSON.parse(document.getElementById("transform-links-json").value);
      } catch {
        throw new Error("Enter link definitions as a valid JSON array.");
      }
      if (!Array.isArray(options.links) || !options.links.length) {
        throw new Error("Enter at least one link definition.");
      }
    }
    if (batchEnabled) {
      formData.append("recipe", JSON.stringify([{ verb: "transform", options }]));
    } else {
      formData.append("options", JSON.stringify(options));
    }
  } else if (state.activeVerb === "protect") {
    endpoint = "/api/v1/protect";
    const mode = protectMode.value;
    const pw = document.getElementById("protect-password").value;
    const options = {
      mode,
      password: pw,
      cert_password: mode === "sign" ? pw : undefined,
      allow_printing: document.getElementById("protect-allow-printing").checked,
      allow_copying: document.getElementById("protect-allow-copying").checked,
    };
    if (mode === "redact") {
      const terms = document.getElementById("protect-redact-terms").value
        .split(",").map((term) => term.trim()).filter(Boolean);
      if (!terms.length) throw new Error("Enter at least one term to redact.");
      options.redact_terms = terms;
    }
    if (mode === "regex_redact") {
      const patterns = document.getElementById("protect-redact-patterns").value
        .split(/\r?\n/).map((pattern) => pattern.trim()).filter(Boolean);
      if (!patterns.length) throw new Error("Enter at least one regular expression to redact.");
      options.regex_patterns = patterns;
    }
    if (mode === "manual_redact") {
      try {
        options.redactions = JSON.parse(document.getElementById("protect-redact-regions").value);
      } catch {
        throw new Error("Enter page regions as a valid JSON array.");
      }
      if (!Array.isArray(options.redactions) || !options.redactions.length) {
        throw new Error("Enter at least one page region to redact.");
      }
    }
    if (mode === "sign") {
      const certificate = document.getElementById("protect-certificate").files[0];
      if (!certificate) throw new Error("Select a PKCS#12 certificate to sign the PDF.");
      formData.append("certificate", certificate);
    }
    formData.append("options", JSON.stringify(options));
  } else if (state.activeVerb === "inspect") {
    endpoint = "/api/v1/inspect";
  }

  const resp = await fetch(endpoint, { method: "POST", body: formData });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Engine error" }));
    throw new Error(err.detail || `Server returned ${resp.status}`);
  }

  const elapsed = Math.round(performance.now() - startTime);

  if (state.activeVerb === "inspect") {
    const report = await resp.json();
    inspectContent.textContent = JSON.stringify(report, null, 2);
    inspectOutput.style.display = "block";
    execMsg.textContent = `Telemetry inspection completed in ${elapsed} ms.`;
    execMsg.className = "exec-status success";
  } else {
    const blob = await resp.blob();
    const downloadUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = downloadUrl;
    const mediaType = blob.type.split(";", 1)[0].trim().toLowerCase();
    const extensions = {
      "application/json": "json",
      "application/zip": "zip",
      "image/png": "png",
      "image/jpeg": "jpg",
      "image/webp": "webp",
      "image/tiff": "tiff",
      "image/svg+xml": "svg",
      "text/markdown": "md",
      "text/csv": "csv",
      "text/plain": "txt",
      "text/html": "html",
      "application/xml": "xml",
      "text/xml": "xml",
      "application/rtf": "rtf",
    };
    const extension = extensions[mediaType] || "pdf";
    const contentDisposition = resp.headers.get("content-disposition") || "";
    const serverFilename = contentDisposition.match(/filename="([^"]+)"/i);
    a.download = serverFilename ? serverFilename[1] : `prism_output.${extension}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(downloadUrl);

    execMsg.textContent = `Export complete (${Math.round(blob.size / 1024)} KB) in ${elapsed} ms!`;
    execMsg.className = "exec-status success";
  }
}

function setBusy(busy) {
  state.processing = busy;
  btnExecute.disabled = busy;
  execSpinner.style.display = busy ? "inline-block" : "none";
  btnExecLabel.style.display = busy ? "none" : "inline-flex";
}

// Progressive Web App (PWA) Service Worker Registration
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register("./service-worker.js")
      .then((reg) => console.log("Prism PWA active:", reg.scope))
      .catch((err) => console.warn("Prism ServiceWorker registration:", err));
  });
}

// 1-Click Desktop / PWA Install Prompt Handler
let deferredInstallPrompt = null;
const btnInstallApp = document.getElementById("btn-install-app");

window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  if (btnInstallApp) {
    btnInstallApp.style.display = "inline-flex";
  }
});

if (btnInstallApp) {
  btnInstallApp.addEventListener("click", async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    const { outcome } = await deferredInstallPrompt.userChoice;
    if (outcome === "accepted") {
      btnInstallApp.style.display = "none";
    }
    deferredInstallPrompt = null;
  });
}
