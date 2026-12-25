"""Structured action, annotation, and telemetry models."""

from __future__ import annotations

import time
import uuid
from typing import Literal

from pydantic import BaseModel, Field

AgentState = Literal[
    "idle",
    "observing",
    "thinking",
    "acting",
    "awaiting_approval",
    "paused_user",
    "stopped",
    "error",
]

ActionKind = Literal[
    "click",
    "double_click",
    "right_click",
    "move",
    "drag",
    "type",
    "key",
    "hotkey",
    "scroll",
    "annotate",
    "clear_annotations",
    "speak",
    "wait",
    "ask_confirm",
    "done",
]

AnnotationShape = Literal["circle", "rect", "arrow", "text", "spotlight", "clear"]


class AnnotationSpec(BaseModel):
    """Overlay annotation drawn in normalized 0..1 screen coordinates."""

    id: str = Field(default_factory=lambda: f"ann-{uuid.uuid4().hex[:8]}")
    shape: AnnotationShape = "circle"
    x: float = Field(default=0.5, ge=0.0, le=1.0)
    y: float = Field(default=0.5, ge=0.0, le=1.0)
    x2: float | None = Field(default=None, ge=0.0, le=1.0)
    y2: float | None = Field(default=None, ge=0.0, le=1.0)
    radius: float = Field(default=0.045, ge=0.01, le=0.45)
    width: float = Field(default=0.14, ge=0.01, le=0.95)
    height: float = Field(default=0.07, ge=0.01, le=0.95)
    label: str = ""
    color: str | None = None
    bg_color: str | None = None
    text_color: str | None = None
    duration_ms: int = Field(default=9000, ge=500, le=60000)


class AgentAction(BaseModel):
    """A single structured step returned by a vision-LLM provider."""

    kind: ActionKind
    # Normalized coordinates [0..1] for resolution independence across monitors
    x: float | None = Field(default=None, ge=0.0, le=1.0)
    y: float | None = Field(default=None, ge=0.0, le=1.0)
    x2: float | None = Field(default=None, ge=0.0, le=1.0)
    y2: float | None = Field(default=None, ge=0.0, le=1.0)
    button: Literal["left", "right", "middle"] = "left"
    text: str = ""
    keys: list[str] = Field(default_factory=list)
    scroll_dy: int = 0
    wait_ms: int = Field(default=350, ge=50, le=10000)
    annotation: AnnotationSpec | None = None
    reason: str = ""
    summary: str = ""
    risk_hint: Literal["none", "low", "medium", "high"] = "none"


class ProviderResponse(BaseModel):
    """Provider output for one real-time observe-plan turn."""

    thought: str = ""
    say: str = ""
    actions: list[AgentAction] = Field(default_factory=list)
    done: bool = False
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw_text: str = ""


class ApprovalRequest(BaseModel):
    """Pending user confirmation for a potentially risky action."""

    id: str = Field(default_factory=lambda: f"apr-{uuid.uuid4().hex[:8]}")
    action: AgentAction
    risk_level: Literal["medium", "high"]
    reason: str
    created_at: float = Field(default_factory=time.time)


class TimelineEntry(BaseModel):
    """Zero-retention text summary item shown in the Activity Log."""

    id: str = Field(default_factory=lambda: f"evt-{uuid.uuid4().hex[:8]}")
    timestamp: float = Field(default_factory=time.time)
    role: Literal["user", "agent", "safety", "system"]
    kind: str
    message: str
    detail: str = ""
    latency_ms: int | None = None
    status: Literal["ok", "paused", "blocked", "dry_run", "info"] = "ok"


class TelemetrySnapshot(BaseModel):
    """Live session performance telemetry."""

    state: AgentState = "idle"
    fps: float = 0.0
    last_latency_ms: int = 0
    steps_taken: int = 0
    actions_executed: int = 0
    annotations_active: int = 0
    frames_skipped: int = 0
    provider: str = "demo"
    model: str = ""
    capture_backend: str = "sandbox"
    input_backend: str = "sandbox"
    task_id: str | None = None
    current_goal: str = ""
    cursor_x: float = 0.5
    cursor_y: float = 0.5
    screen_width: int = 1280
    screen_height: int = 720
    estimated_cost_usd: float = 0.0
