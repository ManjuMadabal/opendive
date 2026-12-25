"""Safety guardrails, risk classification, kill switch, and zero-retention audit log."""

from __future__ import annotations

import re
import time
from collections import deque
from typing import Literal

from .models import AgentAction, TimelineEntry

RiskLevel = Literal["none", "low", "medium", "high"]

_HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-f\b|\bdel\s+/[sq]", re.I), "Permanent file deletion command"),
    (re.compile(r"\bsudo\b|\bchmod\s+777\b|\bmkfs\b|\bdd\s+if=", re.I), "Privileged or destructive system command"),
    (re.compile(r"\bcurl\b.*\|\s*(sh|bash)|\bwget\b.*\|\s*(sh|bash)", re.I), "Piping remote script into shell"),
    (re.compile(r"\b(delete|remove|trash|purge|erase)\s+(all|drafts|files|account|repo|database)\b", re.I), "Irreversible deletion action"),
    (re.compile(r"\b(wire|transfer|pay|checkout|purchase|buy\s+now|place\s+order)\b", re.I), "Financial or payment action"),
    (re.compile(r"\b(drop\s+table|truncate\s+table|git\s+push\s+--force|git\s+reset\s+--hard)\b", re.I), "Destructive code or database operation"),
]

_MEDIUM_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(send|post|publish|submit|tweet|email|reply)\b", re.I), "External communication or submission"),
    (re.compile(r"\b(format|overwrite|replace\s+all)\b", re.I), "Bulk overwrite action"),
    (re.compile(r"\b(password|api[_\s]?key|secret|token|credit\s+card|ssn)\b", re.I), "Sensitive credential or private data"),
]

_RISKY_HOTKEYS = {
    ("ctrl", "shift", "delete"),
    ("cmd", "shift", "backspace"),
    ("alt", "f4"),
    ("cmd", "q"),
}


class SafetyGuard:
    """Real-time safety stack evaluated before every desktop action."""

    def __init__(self, max_log_entries: int = 200) -> None:
        self._log: deque[TimelineEntry] = deque(maxlen=max_log_entries)
        self._last_esc_ts: float = 0.0
        self.emergency_stopped: bool = False

    def classify_action(
        self,
        action: AgentAction,
        context_label: str = "",
    ) -> tuple[RiskLevel, str]:
        """Classify risk level and explanation for a proposed action."""
        if action.kind in ("annotate", "clear_annotations", "speak", "wait", "done", "move"):
            return "none", ""

        if action.kind == "ask_confirm":
            return "high", action.reason or "Agent requested explicit user confirmation."

        if action.risk_hint == "high":
            return "high", action.reason or "Flagged high-risk by planner."

        combined = f"{action.text} {action.reason} {action.summary} {context_label}".strip()

        if action.kind == "hotkey" and action.keys:
            normalized = tuple(k.strip().lower() for k in action.keys)
            if normalized in _RISKY_HOTKEYS:
                return "medium", f"Closing/deleting hotkey detected: {' + '.join(action.keys)}"

        for pattern, reason in _HIGH_RISK_PATTERNS:
            if pattern.search(combined):
                return "high", reason

        for pattern, reason in _MEDIUM_RISK_PATTERNS:
            if pattern.search(combined):
                return "medium", reason

        if action.risk_hint == "medium":
            return "medium", action.reason or "Flagged medium-risk by planner."

        return "low", ""

    def should_pause(
        self,
        action: AgentAction,
        confirm_destructive: bool,
        context_label: str = "",
    ) -> tuple[bool, RiskLevel, str]:
        """Determine whether to pause for human confirmation."""
        if action.kind == "ask_confirm":
            return True, "high", action.reason or "Please review and approve this step."
        if not confirm_destructive:
            return False, "low", ""
        level, reason = self.classify_action(action, context_label=context_label)
        if level in ("medium", "high"):
            return True, level, reason
        return False, level, reason

    def register_escape_press(self, now: float | None = None, window_s: float = 1.0) -> bool:
        """Double-Esc kill switch (matches Skydive UX). Returns True on double tap."""
        ts = time.monotonic() if now is None else now
        if ts - self._last_esc_ts <= window_s:
            self._last_esc_ts = 0.0
            self.emergency_stopped = True
            return True
        self._last_esc_ts = ts
        return False

    def reset_stop(self) -> None:
        self.emergency_stopped = False

    def record(self, entry: TimelineEntry, zero_retention: bool = True) -> TimelineEntry:
        """Append a sanitized text event to the in-memory ring buffer."""
        if zero_retention and len(entry.detail) > 240:
            entry.detail = entry.detail[:237] + "..."
        self._log.append(entry)
        return entry

    def get_log(self) -> list[TimelineEntry]:
        return list(self._log)

    def clear_log(self) -> None:
        self._log.clear()
