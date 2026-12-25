"""Safe local settings persistence (never stores API keys, screenshots, or audio)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .config import OpenDiveConfig

EXCLUDED_KEYS = {"api_key", "has_api_key"}


def default_settings_path() -> Path:
    custom = os.getenv("OPENDIVE_CONFIG_PATH", "").strip()
    if custom:
        return Path(custom).expanduser()
    return Path.home() / ".opendive" / "settings.json"


def load_saved_settings(path: Path | None = None) -> dict[str, Any]:
    """Load persisted non-secret preferences if available."""
    target = path or default_settings_path()
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        allowed = set(OpenDiveConfig.model_fields.keys()) - EXCLUDED_KEYS
        return {k: v for k, v in data.items() if k in allowed}
    except Exception:
        return {}


def save_settings(config: OpenDiveConfig, path: Path | None = None) -> Path | None:
    """Persist non-secret user preferences to disk."""
    target = path or default_settings_path()
    payload = {
        k: v
        for k, v in config.model_dump().items()
        if k not in EXCLUDED_KEYS
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target
    except Exception:
        return None
