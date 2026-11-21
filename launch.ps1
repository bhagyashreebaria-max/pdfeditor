# Prism Document Studio & PDF Editor - PowerShell Launcher
$Host.UI.RawUI.WindowTitle = "Prism Document Studio & PDF Editor"

Write-Host "===================================================================" -ForegroundColor Cyan
Write-Host "    PRISM DOCUMENT STUDIO - HIGH-PERFORMANCE PDF APPLICATION" -ForegroundColor Cyan
Write-Host "===================================================================" -ForegroundColor Cyan
Write-Host ""

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host "[ERROR] Python 3.10+ was not found in PATH." -ForegroundColor Red
    Write-Host "Please install Python from https://www.python.org/"
    Read-Host "Press Enter to exit..."
    exit 1
}

Write-Host "[*] Checking Python dependencies..." -ForegroundColor Gray
python -c "import pymupdf, pikepdf, fastapi, uvicorn, PIL" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[*] Installing dependencies from requirements.txt..." -ForegroundColor Yellow
    python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Failed to install dependencies." -ForegroundColor Red
        Read-Host "Press Enter to exit..."
        exit 1
    }
}

Write-Host "[*] Launching Prism Studio Desktop App..." -ForegroundColor Green
python desktop.py
