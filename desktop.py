#!/usr/bin/env python3
"""
Prism Document Studio & PDF Editor - Desktop Runner
===================================================
Launches the Prism Streaming Engine and opens the studio in a native
borderless desktop application window.

Usage:
    python desktop.py [--port 8000] [--host 127.0.0.1] [--browser]
"""

import argparse
import atexit
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def find_browser_app_command(url: str):
    """Finds an available browser that supports standalone --app window mode."""
    system = platform.system()
    app_flag = f"--app={url}"

    if system == "Windows":
        # Check standard Windows paths for Edge and Chrome
        edge_paths = [
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        ]
        for p in edge_paths:
            if os.path.isfile(p):
                return [p, app_flag]

        chrome_paths = [
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        ]
        for p in chrome_paths:
            if os.path.isfile(p):
                return [p, app_flag]

        # Check PATH for msedge or chrome
        for cmd in ("msedge", "chrome"):
            found = shutil.which(cmd)
            if found:
                return [found, app_flag]

    elif system == "Darwin":  # macOS
        chrome_app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        edge_app = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
        if os.path.isfile(chrome_app):
            return [chrome_app, app_flag]
        if os.path.isfile(edge_app):
            return [edge_app, app_flag]

    elif system == "Linux":
        for cmd in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(cmd)
            if found:
                return [found, app_flag]

    return None


def wait_for_health(host: str, port: int, timeout: float = 15.0) -> bool:
    """Poll the health check endpoint until ready."""
    deadline = time.time() + timeout
    health_url = f"http://{host}:{port}/health"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def main():
    parser = argparse.ArgumentParser(description="Prism Document Studio Desktop App")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Host address (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port number (default: {DEFAULT_PORT})")
    parser.add_argument("--browser", action="store_true", help="Force default browser instead of native app window")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"

    print("=" * 64)
    print("  PRISM DOCUMENT STUDIO & PDF EDITOR")
    print("  High-Performance In-Memory Engine (Up to 20 GB)")
    print("=" * 64)

    # Detect Go or Python runner
    go_bin = shutil.which("go")
    server_proc = None

    def cleanup():
        if server_proc and server_proc.poll() is None:
            print("\nShutting down Prism Engine...")
            server_proc.terminate()
            try:
                server_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server_proc.kill()

    atexit.register(cleanup)

    env = os.environ.copy()
    env["PRISM_HOST"] = args.host
    env["PRISM_PORT"] = str(args.port)

    # Check if compiled binary exists
    compiled_gateway = ROOT_DIR / ("prism-gateway.exe" if platform.system() == "Windows" else "prism-gateway")
    if compiled_gateway.is_file():
        print(f"[*] Starting Prism Gateway binary: {compiled_gateway.name}")
        server_proc = subprocess.Popen([str(compiled_gateway)], cwd=str(ROOT_DIR), env=env)
    elif go_bin:
        print("[*] Starting Go Streaming Gateway + Python Worker...")
        server_proc = subprocess.Popen([go_bin, "run", "."], cwd=str(ROOT_DIR), env=env)
    else:
        print("[*] Go not found in PATH; launching Python engine directly...")
        server_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", args.host, "--port", str(args.port)],
            cwd=str(ROOT_DIR),
            env=env,
        )

    print(f"[*] Waiting for engine to initialize at {url}...")
    if not wait_for_health(args.host, args.port, timeout=25.0):
        print(f"[!] Engine failed to start within timeout. Check logs above.")
        sys.exit(1)

    print(f"[+] Engine is READY and listening at {url}")

    # Launch UI
    app_cmd = None if args.browser else find_browser_app_command(url)
    if app_cmd:
        print(f"[*] Opening native standalone desktop app window...")
        browser_proc = subprocess.Popen(app_cmd)
    else:
        print(f"[*] Opening in system default web browser: {url}")
        webbrowser.open(url)
        browser_proc = None

    print("\n" + "-" * 64)
    print("  Prism Studio is active.")
    print("  Close this window or press Ctrl+C to terminate.")
    print("-" * 64 + "\n")

    try:
        if browser_proc:
            # Wait for either browser window to close or server to stop
            while True:
                if browser_proc.poll() is not None:
                    print("[*] App window closed.")
                    break
                if server_proc.poll() is not None:
                    print("[!] Server terminated unexpectedly.")
                    break
                time.sleep(0.5)
        else:
            server_proc.wait()
    except KeyboardInterrupt:
        print("\n[*] Interrupted by user.")
    finally:
        cleanup()


if __name__ == "__main__":
    main()
