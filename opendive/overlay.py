"""Optional native transparent always-on-top desktop annotation overlay (Tkinter).

Subscribes to the local OpenDive WebSocket stream and draws circles, arrows,
highlight boxes, and customizable text badges directly over your real OS screen.
Run alongside OpenDive: `python -m opendive.overlay --ws ws://localhost:8765/ws`
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from typing import Any

CHROMA_KEY = "#010203"


def run_overlay(ws_url: str = "ws://localhost:8765/ws") -> None:
    try:
        import tkinter as tk
    except ImportError as exc:
        raise SystemExit("Tkinter is required for the native OS overlay.") from exc
    try:
        import websocket  # type: ignore
    except ImportError as exc:
        raise SystemExit("Install websocket-client (`pip install websocket-client`) to run the native overlay.") from exc

    root = tk.Tk()
    root.title("OpenDive Overlay")
    root.attributes("-topmost", True)
    root.overrideredirect(True)
    w = root.winfo_screenwidth()
    h = root.winfo_screenheight()
    root.geometry(f"{w}x{h}+0+0")
    root.configure(bg=CHROMA_KEY)
    try:
        root.wm_attributes("-transparentcolor", CHROMA_KEY)
    except tk.TclError:
        # Linux compositors fall back to subtle alpha
        root.wm_attributes("-alpha", 0.35)

    canvas = tk.Canvas(root, width=w, height=h, bg=CHROMA_KEY, highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    active: dict[str, tuple[dict[str, Any], float]] = {}
    lock = threading.Lock()

    def redraw() -> None:
        canvas.delete("all")
        now = time.time()
        with lock:
            expired = [k for k, (_, exp) in active.items() if now >= exp]
            for k in expired:
                active.pop(k, None)
            items = [v[0] for v in active.values()]

        for ann in items:
            shape = ann.get("shape", "circle")
            color = ann.get("color") or "#38bdf8"
            bg = ann.get("bg_color") or "#0f172a"
            tc = ann.get("text_color") or "#f8fafc"
            x = float(ann.get("x", 0.5)) * w
            y = float(ann.get("y", 0.5)) * h
            label = str(ann.get("label", ""))

            if shape == "circle":
                r = float(ann.get("radius", 0.045)) * min(w, h)
                canvas.create_oval(x - r, y - r, x + r, y + r, outline=color, width=4)
                if label:
                    canvas.create_text(x, y - r - 18, text=label, fill=tc, font=("Helvetica", 13, "bold"))
            elif shape == "rect":
                rw = float(ann.get("width", 0.14)) * w * 0.5
                rh = float(ann.get("height", 0.07)) * h * 0.5
                canvas.create_rectangle(x - rw, y - rh, x + rw, y + rh, outline=color, width=4)
                if label:
                    canvas.create_text(x, y - rh - 16, text=label, fill=tc, font=("Helvetica", 13, "bold"))
            elif shape == "arrow":
                x2 = float(ann.get("x2", ann.get("x", 0.5))) * w
                y2 = float(ann.get("y2", ann.get("y", 0.5))) * h
                canvas.create_line(x, y, x2, y2, fill=color, width=4, arrow=tk.LAST)
                if label:
                    canvas.create_text(x, y - 16, text=label, fill=tc, font=("Helvetica", 13, "bold"))
            elif shape == "text" and label:
                canvas.create_rectangle(x - 160, y - 22, x + 160, y + 22, fill=bg, outline=color, width=2)
                canvas.create_text(x, y, text=label, fill=tc, font=("Helvetica", 14, "bold"))

        root.after(120, redraw)

    def on_message(_ws: Any, message: str) -> None:
        try:
            msg = json.loads(message)
        except json.JSONDecodeError:
            return
        mtype = msg.get("type")
        if mtype == "annotation":
            ann = msg.get("data") or {}
            aid = ann.get("id", str(time.time()))
            dur = float(ann.get("duration_ms", 8000)) / 1000.0
            with lock:
                active[aid] = (ann, time.time() + dur)
        elif mtype == "clear_annotations":
            with lock:
                active.clear()

    def ws_worker() -> None:
        while True:
            try:
                app = websocket.WebSocketApp(ws_url, on_message=on_message)
                app.run_forever()
            except Exception:
                pass
            time.sleep(2.0)

    threading.Thread(target=ws_worker, daemon=True).start()
    redraw()
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenDive native transparent desktop annotation overlay")
    parser.add_argument("--ws", default="ws://localhost:8765/ws", help="OpenDive WebSocket endpoint")
    args = parser.parse_args()
    run_overlay(args.ws)


if __name__ == "__main__":
    main()
