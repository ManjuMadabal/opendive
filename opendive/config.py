"""Configuration schema for OpenDive."""

from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel, Field

ProviderKind = Literal["demo", "ollama", "openai_compat", "gemini", "anthropic"]
CaptureMode = Literal["sandbox", "os"]


class OpenDiveConfig(BaseModel):
    """Runtime configuration controllable from CLI, env vars, or Web Studio."""

    # Model provider
    provider: ProviderKind = Field(
        default_factory=lambda: _env_choice(
            "OPENDIVE_PROVIDER",
            ("demo", "ollama", "openai_compat", "gemini", "anthropic"),
            "demo",
        )
    )
    model: str = Field(default_factory=lambda: os.getenv("OPENDIVE_MODEL", "qwen2.5vl:7b"))
    base_url: str = Field(
        default_factory=lambda: os.getenv("OPENDIVE_BASE_URL", "http://localhost:11434")
    )
    api_key: str = Field(default_factory=lambda: os.getenv("OPENDIVE_API_KEY", ""))

    # Screen & capture
    capture_mode: CaptureMode = Field(
        default_factory=lambda: _env_choice("OPENDIVE_CAPTURE_MODE", ("sandbox", "os"), "sandbox")
    )
    target_fps: float = Field(default=6.0, ge=1.0, le=20.0)
    jpeg_quality: int = Field(default=78, ge=30, le=95)
    diff_threshold: float = Field(
        default=0.015,
        ge=0.0,
        le=0.5,
        description="Minimum normalized perceptual frame change before calling the model again.",
    )
    max_steps_per_task: int = Field(default=18, ge=1, le=100)

    # Cursor & actuation
    mouse_speed: float = Field(
        default=1.0,
        ge=0.25,
        le=3.0,
        description="Cursor animation speed multiplier (lower = easier to follow).",
    )
    dry_run: bool = Field(
        default=False,
        description="Observe and annotate screen without clicking or typing.",
    )

    # Safety & privacy
    confirm_destructive: bool = Field(
        default=True,
        description="Pause and ask user approval before deleting, sending, paying, or running risky commands.",
    )
    user_always_wins: bool = Field(
        default=True,
        description="Pause agent immediately when user moves the pointer or types on the screen.",
    )
    zero_retention: bool = Field(
        default=True,
        description="Never persist screenshots, video frames, or raw audio to disk.",
    )

    # Overlay & voice
    annotations_enabled: bool = True
    annotation_text_color: str = "#f8fafc"
    annotation_bg_color: str = "rgba(15, 23, 42, 0.88)"
    annotation_accent_color: str = "#38bdf8"
    tts_enabled: bool = False
    hotkey: str = "Ctrl+Shift+Space"

    # Prompting
    custom_instructions: str = Field(
        default="",
        description="Extra rules the agent should always respect (e.g., preferred style, apps to avoid).",
    )

    def public_dict(self) -> dict:
        """Return config safe for sending to clients (API key masked)."""
        data = self.model_dump()
        data["has_api_key"] = bool(self.api_key)
        data["api_key"] = ""
        return data


def _env_choice(name: str, choices: tuple[str, ...], default: str):
    val = os.getenv(name, default).strip().lower()
    return val if val in choices else default
