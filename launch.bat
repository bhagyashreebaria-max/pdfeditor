@echo off
title Prism Document Studio & PDF Editor
color 0b

echo ===================================================================
echo     PRISM DOCUMENT STUDIO - HIGH-PERFORMANCE PDF APPLICATION
echo ===================================================================
echo.

where python >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Python 3.10+ was not found in your system PATH.
    echo Please install Python from https://www.python.org/ or the Microsoft Store.
    echo.
    pause
    exit /b 1
)

echo [*] Checking required dependencies...
python -c "import pymupdf, pikepdf, fastapi, uvicorn, PIL" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [*] Installing missing Python dependencies from requirements.txt...
    python -m pip install -r requirements.txt
    if %ERRORLEVEL% NEQ 0 (
        echo [ERROR] Failed to install Python dependencies.
        pause
        exit /b 1
    )
)

echo [*] Launching Prism Studio Desktop App...
python desktop.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Prism application stopped with exit code %ERRORLEVEL%.
    pause
)
