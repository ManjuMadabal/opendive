"""Cross-platform global hotkey & OS-wide double-Esc kill switch (optional pynput)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

try:
    from pynput import keyboard as pynput_kb  # type: ignore
except ImportError:  # pragma: no cover
    pynput_kb = None


class GlobalHotkeyMonitor:
    """Listens system-wide for double-Esc kill switch and toggle shortcut."""

    def __init__(
        self,
        on_emergency_stop: Callable[[], None] | None = None,
        on_toggle_window: Callable[[], None] | None = None,
        esc_window_s: float = 1.0,
    ) -> None:
        self._on_stop = on_emergency_stop
        self._on_toggle = on_toggle_window
        self._esc_window_s = esc_window_s
        self._last_esc = 0.0
        self._listener = None
        self._hotkeys = None
        self.active = False

    @property
    def available(self) -> bool:
        return pynput_kb is not None

    def start(self, hotkey: str = "<ctrl>+<shift>+<space>") -> bool:
        if pynput_kb is None or self.active:
            return False
        try:
            def _on_press(key) -> None:
                if key == pynput_kb.Key.esc:
                    now = time.monotonic()
                    if now - self._last_esc <= self._esc_window_s:
                        self._last_esc = 0.0
                        if self._on_stop is not None:
                            self._on_stop()
                    else:
                        self._last_esc = now

            self._listener = pynput_kb.Listener(on_press=_on_press)
            self._listener.daemon = True
            self._listener.start()

            if self._on_toggle is not None:
                normalized = _to_pynput_hotkey(hotkey)
                self._hotkeys = pynput_kb.GlobalHotKeys({normalized: self._on_toggle})
                self._hotkeys.daemon = True
                self._hotkeys.start()

            self.active = True
            return True
        except Exception:
            self.stop()
            return False

    def stop(self) -> None:
        for obj in (self._listener, self._hotkeys):
            if obj is not None:
                try:
                    obj.stop()
                except Exception:
                    pass
        self._listener = None
        self._hotkeys = None
        self.active = False


def _to_pynput_hotkey(spec: str) -> str:
    """Convert human hotkey strings like 'Ctrl+Shift+Space' to pynput format."""
    parts = [p.strip().lower() for p in spec.replace("<", "").replace(">", "").split("+") if p.strip()]
    mapping = {
        "ctrl": "<ctrl>",
        "control": "<ctrl>",
        "shift": "<shift>",
        "alt": "<alt>",
        "opt": "<alt>",
        "option": "<alt>",
        "cmd": "<cmd>",
        "super": "<cmd>",
        "meta": "<cmd>",
        "space": "<space>",
        "enter": "<enter>",
        "esc": "<esc>",
    }
    return "+".join(mapping.get(p, p) for p in parts) if parts else "<ctrl>+<shift>+<space>"


def bind_agent_stop(loop: asyncio.AbstractEventLoop, coro_factory: Callable[[], asyncio.Future | asyncio.Task | object]) -> Callable[[], None]:
    """Thread-safe callback scheduling an emergency stop coroutine onto the event loop."""
    def _trigger() -> None:
        try:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(coro_factory()))  # type: ignore[arg-type]
        except RuntimeError:
            pass
    return _trigger
