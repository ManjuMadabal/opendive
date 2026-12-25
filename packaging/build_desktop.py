"""Cross-platform PyInstaller builder for standalone OpenDive desktop binaries.

Usage:
    pip install pyinstaller
    python packaging/build_desktop.py
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    entry = ROOT / "opendive" / "launcher_entry.py"
    static_dir = ROOT / "opendive" / "static"
    sep = ";" if os.name == "nt" else ":"
    add_data = f"{static_dir}{sep}opendive/static"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        "OpenDive",
        "--onefile" if platform.system() != "Darwin" else "--onedir",
        "--windowed" if platform.system() in ("Windows", "Darwin") else "--console",
        "--add-data",
        add_data,
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.wsproto_impl",
        "--hidden-import",
        "uvicorn.protocols.websockets.websockets_impl",
        "--hidden-import",
        "wsproto",
        "--hidden-import",
        "websockets",
        "--hidden-import",
        "uvicorn.lifespan.on",
        str(entry),
    ]
    print("Building OpenDive standalone desktop app...")
    print("Command:", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    print(f"\nBuild complete! Check {ROOT / 'dist'}")


if __name__ == "__main__":
    main()
