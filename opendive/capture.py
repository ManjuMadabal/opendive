"""Cross-platform continuous screen capture and interactive Virtual Desktop Sandbox."""

from __future__ import annotations

import io
import math
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFont

# Optional native capture backends
try:
    import mss  # type: ignore
except ImportError:  # pragma: no cover
    mss = None


@dataclass
class HitRegion:
    """Clickable interactive region in normalized 0..1 coordinates."""

    id: str
    label: str
    x1: float
    y1: float
    x2: float
    y2: float
    window: str = "desktop"

    def contains(self, x: float, y: float) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2

    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)


@dataclass
class SandboxState:
    """Live state of the interactive virtual desktop apps."""

    active_window: Literal["sheets", "studio", "notes"] = "sheets"
    # Sheets state
    sheet_rows: list[tuple[str, int, int]] = field(
        default_factory=lambda: [
            ("Organic Search", 1420, 380),
            ("Paid Social", 960, 210),
            ("Referrals", 1180, 440),
            ("Partner Events", 1260, 310),
        ]
    )
    sheet_summed: bool = False
    sheet_formatted: bool = False
    sheet_saved: bool = False
    # Studio state
    studio_layers: list[tuple[str, bool]] = field(
        default_factory=lambda: [
            ("Sky Backdrop", True),
            ("Product Hero", True),
            ("Layer Mask", False),
            ("Headline Text", True),
        ]
    )
    studio_mask_applied: bool = False
    studio_exported: bool = False
    studio_drafts_count: int = 12
    # Notes / Terminal state
    notes_text: str = "Q4 Launch Checklist:\n- Finalize hero banner\n- Verify total signups\n- Send team update"
    notes_scroll: int = 0
    notes_sent: bool = False
    status_toast: str = ""
    toast_expires_at: float = 0.0
    # Pointer tracking
    cursor_x: float = 0.50
    cursor_y: float = 0.45
    last_click_x: float = -1.0
    last_click_y: float = -1.0
    last_click_ts: float = 0.0


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load the sharpest available system TrueType font with safe fallback."""
    candidates: list[str] = []
    if mono:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        ]
    elif bold:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
        ]
    else:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
        ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


class VirtualDesktopSandbox:
    """Renders a crisp, stateful 1280×720 desktop environment for zero-setup testing."""

    WIDTH = 1280
    HEIGHT = 720

    def __init__(self) -> None:
        self.state = SandboxState()
        self._bg = self._build_wallpaper()
        self._f_sm = _load_font(12)
        self._f_sm_b = _load_font(12, bold=True)
        self._f_md = _load_font(14)
        self._f_md_b = _load_font(14, bold=True)
        self._f_lg_b = _load_font(18, bold=True)
        self._f_mono = _load_font(13, mono=True)
        self._regions: list[HitRegion] = []
        self._last_frame_sig: str = ""
        self._cached_frame: Image.Image | None = None

    def reset(self) -> None:
        self.state = SandboxState()
        self._last_frame_sig = ""

    def _build_wallpaper(self) -> Image.Image:
        """Create a calm, high-altitude slate-sky gradient wallpaper."""
        img = Image.new("RGB", (self.WIDTH, self.HEIGHT), (18, 28, 40))
        d = ImageDraw.Draw(img)
        for y in range(self.HEIGHT):
            t = y / (self.HEIGHT - 1)
            # Deep zenith slate-navy -> crisp horizon steel blue -> subtle dusk base
            r = int(17 + 26 * (t ** 1.15) - 6 * math.sin(t * math.pi))
            g = int(26 + 44 * (t ** 1.05))
            b = int(42 + 64 * (t ** 0.95))
            d.line([(0, y), (self.WIDTH, y)], fill=(max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))))
        # Soft atmospheric horizon glow
        glow = Image.new("RGBA", (self.WIDTH, self.HEIGHT), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for radius, alpha in [(520, 14), (380, 18), (240, 22)]:
            gd.ellipse(
                (self.WIDTH * 0.52 - radius, self.HEIGHT * 0.14 - radius * 0.55,
                 self.WIDTH * 0.52 + radius, self.HEIGHT * 0.14 + radius * 0.55),
                fill=(125, 211, 252, alpha),
            )
        img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
        return img

    def get_regions(self) -> dict[str, HitRegion]:
        """Return current clickable regions keyed by region ID."""
        if not self._regions:
            self.render()
        return {r.id: r for r in self._regions}

    def describe_at(self, x: float, y: float) -> str:
        for r in reversed(self._regions):
            if r.contains(x, y):
                return f"{r.window}:{r.label}"
        return ""

    def show_toast(self, message: str, duration_s: float = 4.0) -> None:
        self.state.status_toast = message
        self.state.toast_expires_at = time.time() + duration_s

    def click(self, x: float, y: float, double: bool = False) -> str:
        """Handle a normalized click inside the sandbox desktop and mutate state."""
        s = self.state
        s.cursor_x = max(0.0, min(1.0, x))
        s.cursor_y = max(0.0, min(1.0, y))
        s.last_click_x = s.cursor_x
        s.last_click_y = s.cursor_y
        s.last_click_ts = time.time()
        self._last_frame_sig = ""

        # Check top-most hit regions first
        for region in reversed(self._regions):
            if not region.contains(x, y):
                continue
            rid = region.id
            if rid == "dock_sheets" or rid == "win_sheets":
                s.active_window = "sheets"
                return "Focused Sheets"
            if rid == "dock_studio" or rid == "win_studio":
                s.active_window = "studio"
                return "Focused Canvas Studio"
            if rid == "dock_notes" or rid == "win_notes":
                s.active_window = "notes"
                return "Focused Notes"
            if rid == "sheets_autosum":
                s.active_window = "sheets"
                s.sheet_summed = True
                self.show_toast("Computed Auto-Sum totals: 4,820 signups · 1,340 paid")
                return "Clicked Auto-Sum"
            if rid == "sheets_format":
                s.active_window = "sheets"
                s.sheet_formatted = not s.sheet_formatted
                self.show_toast("Applied clean number & header formatting" if s.sheet_formatted else "Cleared table formatting")
                return "Toggled Format"
            if rid == "sheets_save":
                s.active_window = "sheets"
                s.sheet_saved = True
                self.show_toast("Saved Q4_Launch_Plan.xlsx")
                return "Saved spreadsheet"
            if rid == "studio_mask_btn":
                s.active_window = "studio"
                s.studio_mask_applied = True
                s.studio_layers = [
                    (name, True if name == "Layer Mask" else vis)
                    for name, vis in s.studio_layers
                ]
                self.show_toast("Layer Mask applied to Product Hero")
                return "Applied Layer Mask"
            if rid == "studio_export_btn":
                s.active_window = "studio"
                s.studio_exported = True
                self.show_toast("Exported hero-banner-v2.png (1280×720)")
                return "Exported PNG"
            if rid == "studio_delete_drafts":
                s.active_window = "studio"
                if s.studio_drafts_count > 0:
                    removed = s.studio_drafts_count
                    s.studio_drafts_count = 0
                    self.show_toast(f"Deleted {removed} old draft files")
                    return f"Deleted {removed} old drafts"
                self.show_toast("No drafts left to delete")
                return "No drafts remaining"
            if rid == "notes_send_btn":
                s.active_window = "notes"
                s.notes_sent = True
                self.show_toast("Sent launch update to #launch-team")
                return "Sent update"
            if rid == "notes_clear_btn":
                s.active_window = "notes"
                s.notes_text = ""
                self.show_toast("Cleared note editor")
                return "Cleared note"
            if rid == "notes_body":
                s.active_window = "notes"
                return "Focused note body"
            if rid.startswith("layer_"):
                idx = int(rid.split("_")[1])
                s.active_window = "studio"
                name, vis = s.studio_layers[idx]
                s.studio_layers[idx] = (name, not vis)
                if name == "Layer Mask":
                    s.studio_mask_applied = not vis
                return f"Toggled {name}"
        return "Clicked desktop"

    def type_text(self, text: str) -> None:
        self.state.notes_text += text
        self.state.active_window = "notes"
        self._last_frame_sig = ""

    def press_key(self, key: str) -> None:
        k = key.lower()
        if k in ("enter", "return"):
            self.state.notes_text += "\n"
        elif k in ("backspace", "back"):
            self.state.notes_text = self.state.notes_text[:-1]
        self._last_frame_sig = ""

    def scroll(self, dy: int) -> None:
        self.state.notes_scroll = max(0, min(6, self.state.notes_scroll + (1 if dy < 0 else -1)))
        self._last_frame_sig = ""

    def _px(self, nx: float, ny: float) -> tuple[int, int]:
        return (int(nx * self.WIDTH), int(ny * self.HEIGHT))

    def _add_region(self, rid: str, label: str, x1: int, y1: int, x2: int, y2: int, window: str) -> None:
        self._regions.append(
            HitRegion(
                id=rid,
                label=label,
                x1=x1 / self.WIDTH,
                y1=y1 / self.HEIGHT,
                x2=x2 / self.WIDTH,
                y2=y2 / self.HEIGHT,
                window=window,
            )
        )

    def render(self) -> Image.Image:
        """Render the current sandbox desktop frame."""
        s = self.state
        now = time.time()
        toast = s.status_toast if now < s.toast_expires_at else ""
        click_active = (now - s.last_click_ts) < 0.45
        clock_str = time.strftime("%H:%M")

        sig = (
            f"{s.active_window}|{s.sheet_summed}|{s.sheet_formatted}|{s.sheet_saved}|"
            f"{s.studio_layers}|{s.studio_mask_applied}|{s.studio_exported}|{s.studio_drafts_count}|"
            f"{s.notes_text}|{s.notes_scroll}|{s.notes_sent}|{toast}|{clock_str}|{click_active}"
        )
        if sig == self._last_frame_sig and self._cached_frame is not None and not click_active:
            return self._cached_frame

        self._regions = []
        img = self._bg.copy()
        draw = ImageDraw.Draw(img, "RGBA")

        # ── Top menu bar ────────────────────────────────────────────────
        draw.rectangle([0, 0, self.WIDTH, 32], fill=(12, 17, 25, 215))
        draw.line([0, 32, self.WIDTH, 32], fill=(255, 255, 255, 24), width=1)
        draw.ellipse([16, 9, 30, 23], fill=(56, 189, 248, 255))
        draw.text((40, 8), "OpenDive OS", font=self._f_sm_b, fill=(241, 245, 249, 255))
        active_title = {"sheets": "Sheets", "studio": "Canvas Studio", "notes": "Quick Notes"}[s.active_window]
        draw.text((138, 8), active_title, font=self._f_sm, fill=(203, 213, 225, 255))
        draw.text((258, 8), "File   Edit   View   Window   Help", font=self._f_sm, fill=(148, 163, 184, 220))
        draw.text((self.WIDTH - 138, 8), f"Sandbox · {clock_str}", font=self._f_sm, fill=(203, 213, 225, 255))

        # Subtle desktop shortcut icons (left edge)
        for idx, (lbl, col) in enumerate([("Q4 Plan", (56, 189, 248)), ("Drafts", (251, 191, 36)), ("Assets", (52, 211, 153))]):
            iy = 60 + idx * 82
            draw.rounded_rectangle([24, iy, 68, iy + 40], radius=8, fill=(*col, 42), outline=(*col, 130), width=1)
            draw.text((24, iy + 46), lbl, font=self._f_sm, fill=(226, 232, 240, 230))

        # Draw non-active windows first, active window last for crisp z-order
        order = [w for w in ("notes", "studio", "sheets") if w != s.active_window] + [s.active_window]
        for win in order:
            if win == "sheets":
                self._draw_sheets(draw, focused=(win == s.active_window))
            elif win == "studio":
                self._draw_studio(draw, focused=(win == s.active_window))
            elif win == "notes":
                self._draw_notes(draw, focused=(win == s.active_window))

        # ── Toast notification ─────────────────────────────────────────
        if toast:
            tw = max(260, len(toast) * 7 + 44)
            tx = (self.WIDTH - tw) // 2
            ty = 48
            draw.rounded_rectangle([tx, ty, tx + tw, ty + 36], radius=18, fill=(15, 23, 42, 240), outline=(56, 189, 248, 170), width=1)
            draw.ellipse([tx + 14, ty + 14, tx + 22, ty + 22], fill=(52, 211, 153, 255))
            draw.text((tx + 30, ty + 10), toast, font=self._f_sm_b, fill=(248, 250, 252, 255))

        # ── Bottom Dock ────────────────────────────────────────────────
        dock_w, dock_h = 316, 56
        dx = (self.WIDTH - dock_w) // 2
        dy = self.HEIGHT - dock_h - 14
        draw.rounded_rectangle([dx, dy, dx + dock_w, dy + dock_h], radius=18, fill=(15, 23, 42, 210), outline=(255, 255, 255, 34), width=1)
        dock_items = [
            ("dock_sheets", "Sheets", "sheets", (34, 197, 94)),
            ("dock_studio", "Studio", "studio", (56, 189, 248)),
            ("dock_notes", "Notes", "notes", (251, 191, 36)),
        ]
        for idx, (rid, label, key, accent) in enumerate(dock_items):
            bx = dx + 18 + idx * 98
            by = dy + 8
            is_act = s.active_window == key
            draw.rounded_rectangle([bx, by, bx + 84, by + 40], radius=11, fill=(*accent, 48 if is_act else 22), outline=(*accent, 190 if is_act else 70), width=1)
            draw.text((bx + 20, by + 12), label, font=self._f_sm_b, fill=(241, 245, 249, 255))
            if is_act:
                draw.ellipse([bx + 39, dy + dock_h - 6, bx + 45, dy + dock_h - 1], fill=(248, 250, 252, 255))
            self._add_region(rid, f"Dock {label}", bx, by, bx + 84, by + 40, "dock")

        # Brief ripple on click inside sandbox
        if click_active:
            age = (now - s.last_click_ts) / 0.45
            cx, cy = self._px(s.last_click_x, s.last_click_y)
            r = int(8 + age * 26)
            alpha = int(200 * (1 - age))
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(56, 189, 248, alpha), width=2)

        self._cached_frame = img
        self._last_frame_sig = sig
        return img

    def _draw_window_chrome(self, draw: ImageDraw.ImageDraw, x1: int, y1: int, x2: int, y2: int, title: str, focused: bool, win_id: str) -> None:
        # Soft drop shadow
        shadow_alpha = 95 if focused else 50
        draw.rounded_rectangle([x1 + 6, y1 + 10, x2 + 6, y2 + 12], radius=14, fill=(0, 0, 0, shadow_alpha))
        bg = (21, 27, 36, 252) if focused else (18, 23, 31, 235)
        border = (148, 163, 184, 95) if focused else (255, 255, 255, 28)
        draw.rounded_rectangle([x1, y1, x2, y2], radius=14, fill=bg, outline=border, width=1)
        # Titlebar
        draw.rounded_rectangle([x1, y1, x2, y1 + 38], radius=14, fill=(28, 36, 48, 255))
        draw.rectangle([x1, y1 + 24, x2, y1 + 38], fill=(28, 36, 48, 255))
        draw.line([x1, y1 + 38, x2, y1 + 38], fill=(255, 255, 255, 20), width=1)
        # Traffic lights
        for idx, col in enumerate([(239, 68, 68), (245, 158, 11), (34, 197, 94)]):
            cx = x1 + 18 + idx * 18
            cy = y1 + 19
            draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(*col, 230 if focused else 110))
        draw.text((x1 + 78, y1 + 11), title, font=self._f_sm_b, fill=(226, 232, 240, 255 if focused else 170))
        self._add_region(f"win_{win_id}", title, x1, y1, x2, y2, win_id)

    def _draw_button(
        self,
        draw: ImageDraw.ImageDraw,
        rid: str,
        label: str,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        window: str,
        fill: tuple[int, int, int, int],
        outline: tuple[int, int, int, int],
        text_color: tuple[int, int, int, int] = (248, 250, 252, 255),
    ) -> None:
        draw.rounded_rectangle([x1, y1, x2, y2], radius=8, fill=fill, outline=outline, width=1)
        bbox = draw.textbbox((0, 0), label, font=self._f_sm_b)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text((x1 + (x2 - x1 - tw) // 2, y1 + (y2 - y1 - th) // 2 - 1), label, font=self._f_sm_b, fill=text_color)
        self._add_region(rid, label, x1, y1, x2, y2, window)

    def _draw_sheets(self, draw: ImageDraw.ImageDraw, focused: bool) -> None:
        s = self.state
        x1, y1, x2, y2 = 104, 68, 704, 468
        self._draw_window_chrome(draw, x1, y1, x2, y2, "Sheets — Q4_Launch_Plan.xlsx", focused, "sheets")

        # Toolbar
        draw.rectangle([x1 + 1, y1 + 39, x2 - 1, y1 + 84], fill=(24, 31, 42, 255))
        self._draw_button(draw, "sheets_autosum", "Auto-Sum", x1 + 18, y1 + 48, x1 + 114, y1 + 76, "sheets", (14, 165, 233, 55), (56, 189, 248, 190))
        self._draw_button(draw, "sheets_format", "Format", x1 + 124, y1 + 48, x1 + 204, y1 + 76, "sheets", (255, 255, 255, 18), (255, 255, 255, 48))
        save_label = "Saved ✓" if s.sheet_saved else "Save"
        save_fill = (34, 197, 94, 58) if s.sheet_saved else (56, 189, 248, 42)
        save_out = (52, 211, 153, 210) if s.sheet_saved else (56, 189, 248, 165)
        self._draw_button(draw, "sheets_save", save_label, x2 - 106, y1 + 48, x2 - 18, y1 + 76, "sheets", save_fill, save_out)

        # Table header
        ty = y1 + 102
        cols = [x1 + 22, x1 + 250, x1 + 410, x2 - 22]
        hdr_fill = (14, 165, 233, 55) if s.sheet_formatted else (30, 41, 59, 220)
        draw.rounded_rectangle([cols[0], ty, cols[3], ty + 34], radius=6, fill=hdr_fill)
        draw.text((cols[0] + 14, ty + 9), "Channel", font=self._f_sm_b, fill=(241, 245, 249, 255))
        draw.text((cols[1] + 14, ty + 9), "Signups", font=self._f_sm_b, fill=(241, 245, 249, 255))
        draw.text((cols[2] + 14, ty + 9), "Paid", font=self._f_sm_b, fill=(241, 245, 249, 255))

        for i, (name, signups, paid) in enumerate(s.sheet_rows):
            ry = ty + 38 + i * 42
            if s.sheet_formatted and i % 2 == 1:
                draw.rectangle([cols[0], ry, cols[3], ry + 38], fill=(30, 41, 59, 120))
            draw.line([cols[0], ry + 38, cols[3], ry + 38], fill=(255, 255, 255, 18), width=1)
            draw.text((cols[0] + 14, ry + 11), name, font=self._f_md, fill=(226, 232, 240, 255))
            su_txt = f"{signups:,}" if s.sheet_formatted else str(signups)
            pd_txt = f"{paid:,}" if s.sheet_formatted else str(paid)
            draw.text((cols[1] + 14, ry + 11), su_txt, font=self._f_mono, fill=(203, 213, 225, 255))
            draw.text((cols[2] + 14, ry + 11), pd_txt, font=self._f_mono, fill=(203, 213, 225, 255))

        # Total row
        try_y = ty + 38 + len(s.sheet_rows) * 42 + 8
        total_fill = (16, 185, 129, 36) if s.sheet_summed else (255, 255, 255, 10)
        draw.rounded_rectangle([cols[0], try_y, cols[3], try_y + 42], radius=8, fill=total_fill, outline=(52, 211, 153, 150) if s.sheet_summed else (255, 255, 255, 24), width=1)
        draw.text((cols[0] + 14, try_y + 12), "Total", font=self._f_md_b, fill=(248, 250, 252, 255))
        draw.text((cols[1] + 14, try_y + 12), "4,820" if s.sheet_summed else "—", font=self._f_mono, fill=(52, 211, 153, 255) if s.sheet_summed else (148, 163, 184, 180))
        draw.text((cols[2] + 14, try_y + 12), "1,340" if s.sheet_summed else "—", font=self._f_mono, fill=(52, 211, 153, 255) if s.sheet_summed else (148, 163, 184, 180))

        # Mini caption
        draw.text((cols[0], y2 - 36), "Tip: Click Auto-Sum, Format, or Save — or ask OpenDive by voice.", font=self._f_sm, fill=(148, 163, 184, 210))

    def _draw_studio(self, draw: ImageDraw.ImageDraw, focused: bool) -> None:
        s = self.state
        x1, y1, x2, y2 = 590, 120, 1218, 560
        self._draw_window_chrome(draw, x1, y1, x2, y2, "Canvas Studio — hero-banner.psd", focused, "studio")

        # Canvas preview area
        cx1, cy1, cx2, cy2 = x1 + 20, y1 + 58, x1 + 382, y2 - 74
        draw.rounded_rectangle([cx1, cy1, cx2, cy2], radius=10, fill=(12, 18, 28, 255), outline=(255, 255, 255, 24), width=1)
        # Artboard inside canvas
        ax1, ay1, ax2, ay2 = cx1 + 28, cy1 + 42, cx2 - 28, cy2 - 42
        draw.rounded_rectangle([ax1, ay1, ax2, ay2], radius=8, fill=(24, 52, 82, 255))
        if s.studio_mask_applied:
            # Soft radial spotlight mask effect
            draw.ellipse([ax1 + 42, ay1 + 22, ax2 - 42, ay2 - 22], fill=(56, 189, 248, 92), outline=(125, 211, 252, 220), width=2)
            draw.text((ax1 + 78, ay1 + 88), "OpenDive", font=self._f_lg_b, fill=(248, 250, 252, 255))
            draw.text((ax1 + 88, ay1 + 116), "Mask Active", font=self._f_sm_b, fill=(125, 211, 252, 255))
        else:
            draw.rounded_rectangle([ax1 + 56, ay1 + 36, ax2 - 56, ay2 - 36], radius=10, fill=(38, 72, 108, 255))
            draw.text((ax1 + 78, ay1 + 88), "OpenDive", font=self._f_lg_b, fill=(248, 250, 252, 230))
            draw.text((ax1 + 92, ay1 + 116), "Unmasked", font=self._f_sm, fill=(148, 163, 184, 220))

        # Layers panel
        lx1, ly1, lx2 = x1 + 402, y1 + 58, x2 - 20
        draw.text((lx1, ly1), "Layers", font=self._f_sm_b, fill=(203, 213, 225, 255))
        for i, (name, vis) in enumerate(s.studio_layers):
            ry = ly1 + 26 + i * 44
            fill = (56, 189, 248, 42) if (name == "Layer Mask" and vis) else (30, 41, 59, 190)
            outline = (56, 189, 248, 180) if (name == "Layer Mask" and vis) else (255, 255, 255, 24)
            draw.rounded_rectangle([lx1, ry, lx2, ry + 36], radius=7, fill=fill, outline=outline, width=1)
            dot_col = (52, 211, 153, 255) if vis else (100, 116, 139, 180)
            draw.ellipse([lx1 + 12, ry + 13, lx1 + 22, ry + 23], fill=dot_col)
            draw.text((lx1 + 30, ry + 10), name, font=self._f_sm_b if vis else self._f_sm, fill=(241, 245, 249, 255 if vis else 140))
            self._add_region(f"layer_{i}", f"Layer {name}", lx1, ry, lx2, ry + 36, "studio")

        # Bottom action buttons
        by1, by2 = y2 - 54, y2 - 20
        self._draw_button(draw, "studio_mask_btn", "Add Mask", x1 + 20, by1, x1 + 124, by2, "studio", (14, 165, 233, 55), (56, 189, 248, 195))
        exp_lbl = "Exported ✓" if s.studio_exported else "Export PNG"
        self._draw_button(draw, "studio_export_btn", exp_lbl, x1 + 134, by1, x1 + 250, by2, "studio", (255, 255, 255, 18), (255, 255, 255, 52))
        del_lbl = f"Delete Drafts ({s.studio_drafts_count})" if s.studio_drafts_count > 0 else "No Drafts"
        self._draw_button(draw, "studio_delete_drafts", del_lbl, lx1, by1, lx2, by2, "studio", (239, 68, 68, 42), (239, 68, 68, 175), (254, 202, 202, 255))

    def _draw_notes(self, draw: ImageDraw.ImageDraw, focused: bool) -> None:
        s = self.state
        x1, y1, x2, y2 = 96, 336, 560, 628
        self._draw_window_chrome(draw, x1, y1, x2, y2, "Quick Notes — Launch Update", focused, "notes")
        bx1, by1, bx2, by2 = x1 + 18, y1 + 52, x2 - 18, y2 - 60
        draw.rounded_rectangle([bx1, by1, bx2, by2], radius=8, fill=(14, 19, 27, 255), outline=(255, 255, 255, 24), width=1)
        self._add_region("notes_body", "Note Editor", bx1, by1, bx2, by2, "notes")
        lines = s.notes_text.splitlines() or [""]
        visible = lines[s.notes_scroll : s.notes_scroll + 8]
        for idx, line in enumerate(visible):
            draw.text((bx1 + 14, by1 + 14 + idx * 21), line[:54], font=self._f_mono, fill=(226, 232, 240, 245))
        # Action buttons
        ab1, ab2 = y2 - 46, y2 - 14
        send_lbl = "Sent ✓" if s.notes_sent else "Send Update"
        self._draw_button(draw, "notes_send_btn", send_lbl, x1 + 18, ab1, x1 + 148, ab2, "notes", (245, 158, 11, 46), (251, 191, 36, 175), (254, 243, 199, 255))
        self._draw_button(draw, "notes_clear_btn", "Clear", x2 - 96, ab1, x2 - 18, ab2, "notes", (255, 255, 255, 16), (255, 255, 255, 45))


class ScreenManager:
    """Unified screen capture manager supporting real OS displays and the sandbox."""

    def __init__(self, mode: str = "sandbox") -> None:
        self.mode = mode
        self.sandbox = VirtualDesktopSandbox()
        self._prev_thumb: Image.Image | None = None
        self.active_backend: str = "sandbox"
        self._mss = None
        if mss is not None:
            try:
                self._mss = mss.mss()
            except Exception:
                self._mss = None

    def os_capture_available(self) -> bool:
        if self._mss is not None:
            return True
        if shutil.which("scrot") or shutil.which("import"):
            return True
        return False

    def capture_image(self) -> tuple[Image.Image, str]:
        if self.mode == "os":
            img = self._capture_os()
            if img is not None:
                return img, self.active_backend
        self.active_backend = "sandbox"
        return self.sandbox.render(), "sandbox"

    def _capture_os(self) -> Image.Image | None:
        if self._mss is not None:
            try:
                monitor = self._mss.monitors[1] if len(self._mss.monitors) > 1 else self._mss.monitors[0]
                shot = self._mss.grab(monitor)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                self.active_backend = "mss"
                return img
            except Exception:
                pass
        if shutil.which("scrot"):
            try:
                proc = subprocess.run(["scrot", "-o", "/dev/stdout"], capture_output=True, timeout=2.0, check=True)
                img = Image.open(io.BytesIO(proc.stdout)).convert("RGB")
                self.active_backend = "scrot"
                return img
            except Exception:
                pass
        return None

    def capture_jpeg(self, quality: int = 78, max_width: int = 1280) -> tuple[bytes, int, int, float, str]:
        """Capture frame, return (jpeg_bytes, width, height, diff_score, backend)."""
        img, backend = self.capture_image()
        orig_w, orig_h = img.size
        if orig_w > max_width:
            ratio = max_width / orig_w
            img = img.resize((max_width, int(orig_h * ratio)), Image.Resampling.BILINEAR)
        diff = self._compute_diff(img)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        return buf.getvalue(), img.size[0], img.size[1], diff, backend

    def _compute_diff(self, img: Image.Image) -> float:
        """Fast normalized mean absolute pixel delta between consecutive frames."""
        thumb = img.resize((64, 36), Image.Resampling.BILINEAR).convert("L")
        if self._prev_thumb is None:
            self._prev_thumb = thumb
            return 1.0
        delta = ImageChops.difference(self._prev_thumb, thumb)
        self._prev_thumb = thumb
        hist = delta.histogram()
        total_px = 64 * 36
        weighted = sum(val * count for val, count in enumerate(hist))
        return weighted / (total_px * 255.0)
