#!/usr/bin/env bash
# Prism Document Studio & PDF Editor - Unix / macOS Launcher
set -e

echo "==================================================================="
echo "    PRISM DOCUMENT STUDIO - HIGH-PERFORMANCE PDF APPLICATION"
echo "==================================================================="
echo ""

PYTHON_BIN=""
for cmd in python3 python; do
    if command -v "$cmd" >/dev/null 2>&1; then
        PYTHON_BIN="$cmd"
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "[ERROR] Python 3.10+ was not found in PATH."
    echo "Please install Python 3 from https://www.python.org/ or your package manager."
    exit 1
fi

echo "[*] Using Python: $($PYTHON_BIN --version)"
echo "[*] Checking Python dependencies..."

if ! $PYTHON_BIN -c "import pymupdf, pikepdf, fastapi, uvicorn, PIL" >/dev/null 2>&1; then
    echo "[*] Installing dependencies from requirements.txt..."
    $PYTHON_BIN -m pip install -r requirements.txt
fi

echo "[*] Launching Prism Studio Desktop App..."
$PYTHON_BIN desktop.py
