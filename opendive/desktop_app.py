"""Native desktop launcher for OpenDive.

Starts the local OpenDive server on a free port and opens the Studio inside:
1. A native pywebview window (if `pywebview` is installed),
2. A chromeless Chromium/Edge/Brave/Chrome `--app=` window, or
3. The system default web browser.
"""

from __future__ import annotations

import argparse
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from .config import OpenDiveConfig
from .server import create_app
from .storage import load_saved_settings


def pick_free_port(host: str = "127.0.0.1", preferred: int = 8765) -> int:
    """Return preferred port if free, otherwise ask the OS for an ephemeral port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, preferred))
            return int(s.getsockname()[1])
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def wait_for_server(url: str, timeout_s: float = 12.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=0.6) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.1)
    return False


def find_app_browser() -> str | None:
    """Locate a Chromium-family browser supporting `--app=<url>` chromeless mode."""
    candidates = [
        "google-chrome",
        "chromium",
        "chromium-browser",
        "microsoft-edge",
        "brave-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return found
        if cand.startswith("/") or cand.startswith("C:\\"):
            from pathlib import Path

            if Path(cand).exists():
                return cand
    return None


def launch_ui(url: str, no_browser: bool = False) -> None:
    """Open OpenDive Live Studio as a native app window whenever possible."""
    if no_browser:
        return
    try:
        import webview  # type: ignore

        webview.create_window(
            "OpenDive",
            url,
            width=1280,
            height=800,
            min_size=(900, 620),
            background_color="#0b0e13",
        )
        webview.start()
        return
    except Exception:
        pass

    browser_bin = find_app_browser()
    if browser_bin:
        try:
            proc = subprocess.Popen(
                [browser_bin, f"--app={url}", "--window-size=1280,820"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            proc.wait()
            return
        except Exception:
            pass

    webbrowser.open(url)
    print("  OpenDive is running in your browser. Press Ctrl+C to quit.")
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(prog="opendive-desktop", description="Launch OpenDive as a native desktop app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--provider", choices=["demo", "ollama", "openai_compat", "gemini", "anthropic"], default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--mode", choices=["sandbox", "os"], default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    saved = load_saved_settings()
    base = OpenDiveConfig(**saved) if saved else OpenDiveConfig()
    if args.provider:
        base.provider = args.provider
    if args.model:
        base.model = args.model
    if args.mode:
        base.capture_mode = args.mode
    if args.dry_run:
        base.dry_run = True

    port = pick_free_port(args.host, args.port)
    url = f"http://{args.host}:{port}"
    app = create_app(base)
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=port, log_level="warning"))

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    if not wait_for_server(url):
        print("Failed to start OpenDive server.", file=sys.stderr)
        sys.exit(1)

    print(f"\n  OpenDive Desktop  ->  {url}")
    print(f"  Provider: {base.provider} | Mode: {base.capture_mode} | Hotkey: {base.hotkey}\n")

    try:
        launch_ui(url, no_browser=args.no_browser)
    finally:
        server.should_exit = True
        thread.join(timeout=3.0)


if __name__ == "__main__":
    main()
