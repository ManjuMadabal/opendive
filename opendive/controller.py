"""Smooth cross-platform desktop input controller with cubic-bezier cursor motion."""

from __future__ import annotations

import asyncio
import math
import shutil
import subprocess
from collections.abc import Awaitable, Callable

from .capture import ScreenManager

# Optional native desktop control backends
try:
    from pynput import keyboard as pynput_kb  # type: ignore
    from pynput import mouse as pynput_mouse  # type: ignore
except ImportError:  # pragma: no cover
    pynput_kb = None
    pynput_mouse = None

try:
    import pyautogui  # type: ignore

    pyautogui.FAILSAFE = False
except ImportError:  # pragma: no cover
    pyautogui = None


def bezier_path(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    steps: int = 12,
) -> list[tuple[float, float]]:
    """Generate smooth eased cursor waypoints between two normalized coordinates."""
    dx = x1 - x0
    dy = y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 0.008 or steps <= 1:
        return [(x1, y1)]
    # Gentle perpendicular arc for natural human-like movement
    cx = (x0 + x1) * 0.5 - dy * 0.08
    cy = (y0 + y1) * 0.5 + dx * 0.08
    pts: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        u = i / steps
        # Ease-in-out cubic
        t = 4 * u * u * u if u < 0.5 else 1 - ((-2 * u + 2) ** 3) / 2
        px = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t ** 2 * x1
        py = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t ** 2 * y1
        pts.append((max(0.0, min(1.0, px)), max(0.0, min(1.0, py))))
    return pts


class InputController:
    """Executes real OS mouse/keyboard actions or routes them to the sandbox."""

    def __init__(self, screen: ScreenManager) -> None:
        self.screen = screen
        self.cursor_x: float = 0.50
        self.cursor_y: float = 0.45
        self._mouse = None
        self._kb = None
        self._has_xdotool = shutil.which("xdotool") is not None
        if pynput_mouse is not None:
            try:
                self._mouse = pynput_mouse.Controller()
                self._kb = pynput_kb.Controller()
            except Exception:
                self._mouse = None
                self._kb = None

    @property
    def backend_name(self) -> str:
        if self.screen.mode == "sandbox":
            return "sandbox"
        if self._mouse is not None:
            return "pynput"
        if pyautogui is not None:
            return "pyautogui"
        if self._has_xdotool:
            return "xdotool"
        return "sandbox"

    async def smooth_move(
        self,
        target_x: float,
        target_y: float,
        speed: float = 1.0,
        on_cursor: Callable[[float, float], Awaitable[None]] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        """Animate cursor along a smooth curve scaled by user's mouse_speed setting."""
        dist = math.hypot(target_x - self.cursor_x, target_y - self.cursor_y)
        base_duration = max(0.10, min(0.65, dist * 0.65))
        duration = base_duration / max(0.25, speed)
        steps = max(4, min(20, int(duration / 0.022)))
        delay = duration / steps

        for px, py in bezier_path(self.cursor_x, self.cursor_y, target_x, target_y, steps=steps):
            if is_cancelled and is_cancelled():
                return
            self.cursor_x = px
            self.cursor_y = py
            self.screen.sandbox.state.cursor_x = px
            self.screen.sandbox.state.cursor_y = py
            if self.screen.mode == "os":
                self._os_move(px, py)
            if on_cursor is not None:
                await on_cursor(px, py)
            await asyncio.sleep(delay)

    def _screen_px(self, nx: float, ny: float) -> tuple[int, int]:
        return (int(nx * self.screen.sandbox.WIDTH), int(ny * self.screen.sandbox.HEIGHT))

    def _os_move(self, nx: float, ny: float) -> None:
        sx, sy = self._screen_px(nx, ny)
        if self._mouse is not None:
            try:
                self._mouse.position = (sx, sy)
                return
            except Exception:
                pass
        if pyautogui is not None:
            try:
                pyautogui.moveTo(sx, sy)
                return
            except Exception:
                pass
        if self._has_xdotool:
            subprocess.run(["xdotool", "mousemove", str(sx), str(sy)], check=False, timeout=1.0)

    def click(self, x: float, y: float, button: str = "left", double: bool = False) -> str:
        self.cursor_x = x
        self.cursor_y = y
        if self.screen.mode == "sandbox" or self.backend_name == "sandbox":
            return self.screen.sandbox.click(x, y, double=double)
        sx, sy = self._screen_px(x, y)
        if self._mouse is not None and pynput_mouse is not None:
            btn = {"left": pynput_mouse.Button.left, "right": pynput_mouse.Button.right, "middle": pynput_mouse.Button.middle}.get(button, pynput_mouse.Button.left)
            self._mouse.position = (sx, sy)
            self._mouse.click(btn, 2 if double else 1)
            return f"Clicked ({sx}, {sy})"
        if pyautogui is not None:
            pyautogui.click(sx, sy, clicks=2 if double else 1, button=button)
            return f"Clicked ({sx}, {sy})"
        if self._has_xdotool:
            bnum = {"left": "1", "middle": "2", "right": "3"}.get(button, "1")
            cmd = ["xdotool", "mousemove", str(sx), str(sy), "click"]
            if double:
                cmd += ["--repeat", "2"]
            cmd.append(bnum)
            subprocess.run(cmd, check=False, timeout=1.0)
            return f"Clicked ({sx}, {sy})"
        return f"Clicked ({sx}, {sy})"

    def type_text(self, text: str) -> str:
        if self.screen.mode == "sandbox" or self.backend_name == "sandbox":
            self.screen.sandbox.type_text(text)
            return f"Typed {len(text)} chars"
        if self._kb is not None:
            self._kb.type(text)
            return f"Typed {len(text)} chars"
        if pyautogui is not None:
            pyautogui.write(text, interval=0.015)
            return f"Typed {len(text)} chars"
        if self._has_xdotool:
            subprocess.run(["xdotool", "type", "--clearmodifiers", text], check=False, timeout=3.0)
            return f"Typed {len(text)} chars"
        return f"Typed {len(text)} chars"

    def press_key(self, key: str) -> str:
        if self.screen.mode == "sandbox" or self.backend_name == "sandbox":
            self.screen.sandbox.press_key(key)
            return f"Pressed {key}"
        if pyautogui is not None:
            pyautogui.press(key)
            return f"Pressed {key}"
        if self._has_xdotool:
            subprocess.run(["xdotool", "key", key], check=False, timeout=1.0)
            return f"Pressed {key}"
        return f"Pressed {key}"

    def hotkey(self, keys: list[str]) -> str:
        if self.screen.mode == "sandbox" or self.backend_name == "sandbox":
            return f"Hotkey {'+'.join(keys)} (sandbox)"
        if pyautogui is not None:
            pyautogui.hotkey(*keys)
            return f"Hotkey {'+'.join(keys)}"
        if self._has_xdotool:
            subprocess.run(["xdotool", "key", "+".join(keys)], check=False, timeout=1.0)
            return f"Hotkey {'+'.join(keys)}"
        return f"Hotkey {'+'.join(keys)}"

    def scroll(self, dy: int) -> str:
        if self.screen.mode == "sandbox" or self.backend_name == "sandbox":
            self.screen.sandbox.scroll(dy)
            return f"Scrolled {dy}"
        if pyautogui is not None:
            pyautogui.scroll(dy)
            return f"Scrolled {dy}"
        if self._has_xdotool:
            btn = "4" if dy > 0 else "5"
            subprocess.run(["xdotool", "click", "--repeat", str(max(1, abs(dy))), btn], check=False, timeout=1.0)
            return f"Scrolled {dy}"
        return f"Scrolled {dy}"
