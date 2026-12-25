"""Real-time observe-plan-annotate-act AgentLoop with live steering and safety pauses."""

from __future__ import annotations

import asyncio
import base64
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from .capture import ScreenManager
from .config import OpenDiveConfig
from .controller import InputController
from .models import (
    AgentAction,
    AgentState,
    AnnotationSpec,
    ApprovalRequest,
    TelemetrySnapshot,
    TimelineEntry,
)
from .providers import plan_next_step
from .safety import SafetyGuard

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class OpenDiveAgent:
    """Orchestrates live screen streaming, vision inference, annotations, and safe actuation."""

    def __init__(self, config: OpenDiveConfig) -> None:
        self.config = config
        self.screen = ScreenManager(mode=config.capture_mode)
        self.controller = InputController(self.screen)
        self.safety = SafetyGuard()

        self.state: AgentState = "idle"
        self.current_goal: str = ""
        self.task_id: str | None = None

        self._broadcast_cb: EventCallback | None = None
        self._task: asyncio.Task[None] | None = None
        self._capture_task: asyncio.Task[None] | None = None
        self._cancel_event = asyncio.Event()
        self._steering_queue: list[str] = []
        self._pending_approval: ApprovalRequest | None = None
        self._approval_future: asyncio.Future[bool] | None = None
        self._active_annotations: dict[str, tuple[AnnotationSpec, float]] = {}

        # Metrics
        self._fps: float = 0.0
        self._last_latency_ms: int = 0
        self._steps_taken: int = 0
        self._actions_executed: int = 0
        self._frames_skipped: int = 0
        self._estimated_cost_usd: float = 0.0
        self._last_frame_bytes: bytes = b""
        self._last_frame_size: tuple[int, int] = (1280, 720)
        self._last_diff: float = 1.0
        self._running = False

    def set_broadcaster(self, cb: EventCallback) -> None:
        self._broadcast_cb = cb

    async def _emit(self, payload: dict[str, Any]) -> None:
        if self._broadcast_cb is not None:
            await self._broadcast_cb(payload)

    def telemetry(self) -> TelemetrySnapshot:
        self._prune_annotations()
        return TelemetrySnapshot(
            state=self.state,
            fps=round(self._fps, 1),
            last_latency_ms=self._last_latency_ms,
            steps_taken=self._steps_taken,
            actions_executed=self._actions_executed,
            annotations_active=len(self._active_annotations),
            frames_skipped=self._frames_skipped,
            provider=self.config.provider,
            model=self._display_model(),
            capture_backend=self.screen.active_backend,
            input_backend=self.controller.backend_name,
            task_id=self.task_id,
            current_goal=self.current_goal,
            cursor_x=round(self.controller.cursor_x, 4),
            cursor_y=round(self.controller.cursor_y, 4),
            screen_width=self._last_frame_size[0],
            screen_height=self._last_frame_size[1],
            estimated_cost_usd=round(self._estimated_cost_usd, 5),
        )

    def _display_model(self) -> str:
        if self.config.provider == "demo":
            return "builtin-sandbox-v1"
        return self.config.model

    def active_annotations(self) -> list[dict[str, Any]]:
        self._prune_annotations()
        return [ann.model_dump() for ann, _ in self._active_annotations.values()]

    def _prune_annotations(self) -> None:
        now = time.time()
        expired = [aid for aid, (_, exp) in self._active_annotations.items() if now >= exp]
        for aid in expired:
            self._active_annotations.pop(aid, None)

    async def start_stream(self) -> None:
        if self._capture_task is not None and not self._capture_task.done():
            return
        self._running = True
        self._capture_task = asyncio.create_task(self._stream_loop())

    async def stop_stream(self) -> None:
        self._running = False
        await self.emergency_stop("Server shutting down")
        if self._capture_task is not None:
            self._capture_task.cancel()
            try:
                await self._capture_task
            except asyncio.CancelledError:
                pass
            self._capture_task = None

    async def _stream_loop(self) -> None:
        """Continuous low-latency screen frame stream (Skydive-style live feed)."""
        frame_count = 0
        window_start = time.monotonic()
        last_push = 0.0
        while self._running:
            t0 = time.monotonic()
            interval = 1.0 / max(1.0, min(20.0, self.config.target_fps))
            self.screen.mode = self.config.capture_mode
            jpeg, w, h, diff, _backend = await asyncio.to_thread(
                self.screen.capture_jpeg,
                self.config.jpeg_quality,
                1280,
            )
            self._last_frame_bytes = jpeg
            self._last_frame_size = (w, h)
            self._last_diff = diff
            frame_count += 1
            elapsed = time.monotonic() - window_start
            if elapsed >= 1.0:
                self._fps = frame_count / elapsed
                frame_count = 0
                window_start = time.monotonic()

            # Always push on change, or heartbeat every 0.8s so newly connected clients stay live
            now = time.monotonic()
            if diff >= self.config.diff_threshold or (now - last_push) >= 0.8:
                b64 = base64.b64encode(jpeg).decode("ascii")
                await self._emit({"type": "frame", "data": b64, "width": w, "height": h})
                last_push = now
            else:
                self._frames_skipped += 1

            await self._emit({"type": "telemetry", "data": self.telemetry().model_dump()})
            spent = time.monotonic() - t0
            await asyncio.sleep(max(0.02, interval - spent))

    async def _set_state(self, state: AgentState) -> None:
        self.state = state
        await self._emit({"type": "telemetry", "data": self.telemetry().model_dump()})

    async def _log(
        self,
        role: str,
        kind: str,
        message: str,
        detail: str = "",
        latency_ms: int | None = None,
        status: str = "ok",
    ) -> None:
        entry = self.safety.record(
            TimelineEntry(
                role=role,  # type: ignore[arg-type]
                kind=kind,
                message=message,
                detail=detail,
                latency_ms=latency_ms,
                status=status,  # type: ignore[arg-type]
            ),
            zero_retention=self.config.zero_retention,
        )
        await self._emit({"type": "timeline", "data": entry.model_dump()})

    async def submit_goal(self, goal: str, source: str = "text") -> None:
        """Start a new goal or steer the running session mid-task."""
        text = goal.strip()
        if not text:
            return
        self.safety.reset_stop()

        # Mid-task steering if already active!
        if self._task is not None and not self._task.done() and self.state in ("observing", "thinking", "acting"):
            self._steering_queue.append(text)
            await self._log("user", f"steer:{source}", f"Steered: {text}", status="info")
            await self._emit({"type": "speak", "text": "Got it — adjusting course.", "source": "steer"})
            return

        # Cancel any stale paused task
        if self._task is not None and not self._task.done():
            self._cancel_event.set()
            if self._approval_future and not self._approval_future.done():
                self._approval_future.set_result(False)
            await asyncio.sleep(0.05)

        self._cancel_event.clear()
        self._steering_queue.clear()
        self.current_goal = text
        self.task_id = uuid.uuid4().hex[:8]
        self._steps_taken = 0
        await self._log("user", source, text, status="info")
        self._task = asyncio.create_task(self._run_goal(text))

    async def emergency_stop(self, reason: str = "Stopped by user") -> None:
        self._cancel_event.set()
        self.safety.emergency_stopped = True
        if self._approval_future and not self._approval_future.done():
            self._approval_future.set_result(False)
        self._pending_approval = None
        await self._emit({"type": "approval_resolved", "id": None, "approved": False})
        if self.state != "idle":
            await self._log("safety", "stop", reason, status="blocked")
        await self._set_state("stopped")
        await asyncio.sleep(0.05)
        await self._set_state("idle")

    async def user_took_over(self, event_kind: str = "pointer") -> None:
        """Skydive-style 'user always wins' interrupt when user clicks/types on viewport."""
        if not self.config.user_always_wins:
            return
        if self.state in ("observing", "thinking", "acting"):
            self._cancel_event.set()
            await self._set_state("paused_user")
            await self._log(
                "safety",
                "takeover",
                f"Paused — user took control ({event_kind})",
                status="paused",
            )

    async def resolve_approval(self, approval_id: str, approved: bool) -> bool:
        if self._pending_approval is None or self._approval_future is None:
            return False
        if approval_id and self._pending_approval.id != approval_id:
            return False
        if not self._approval_future.done():
            self._approval_future.set_result(approved)
        await self._emit({"type": "approval_resolved", "id": self._pending_approval.id, "approved": approved})
        self._pending_approval = None
        return True

    async def add_annotation(self, ann: AnnotationSpec) -> None:
        if not self.config.annotations_enabled:
            return
        if ann.shape == "clear":
            await self.clear_annotations()
            return
        if ann.color is None:
            ann.color = self.config.annotation_accent_color
        if ann.bg_color is None:
            ann.bg_color = self.config.annotation_bg_color
        if ann.text_color is None:
            ann.text_color = self.config.annotation_text_color
        self._active_annotations[ann.id] = (ann, time.time() + ann.duration_ms / 1000.0)
        await self._emit({"type": "annotation", "data": ann.model_dump()})

    async def clear_annotations(self) -> None:
        self._active_annotations.clear()
        await self._emit({"type": "clear_annotations"})

    async def _run_goal(self, goal: str) -> None:
        history: list[str] = []
        try:
            for step in range(1, self.config.max_steps_per_task + 1):
                if self._cancel_event.is_set():
                    return
                self._steps_taken = step
                await self._set_state("observing")

                # Ensure we have a fresh frame before planning
                jpeg, w, h, _diff, _ = await asyncio.to_thread(
                    self.screen.capture_jpeg,
                    self.config.jpeg_quality,
                    1280,
                )
                self._last_frame_bytes = jpeg
                self._last_frame_size = (w, h)

                await self._set_state("thinking")
                steering = list(self._steering_queue)
                self._steering_queue.clear()

                resp = await plan_next_step(
                    config=self.config,
                    image_bytes=jpeg,
                    sandbox=self.screen.sandbox,
                    goal=goal,
                    step=step,
                    history=history,
                    steering=steering,
                )
                self._last_latency_ms = resp.latency_ms
                if self.config.provider not in ("demo", "ollama"):
                    # Rough illustrative estimate for BYOK API providers
                    self._estimated_cost_usd += (resp.prompt_tokens * 0.15 + resp.completion_tokens * 0.60) / 1_000_000

                if resp.say:
                    await self._log("agent", "say", resp.say, detail=resp.thought, latency_ms=resp.latency_ms)
                    await self._emit({"type": "speak", "text": resp.say, "tts": self.config.tts_enabled})

                if self._cancel_event.is_set():
                    return

                await self._set_state("acting")
                for action in resp.actions:
                    if self._cancel_event.is_set():
                        return
                    outcome = await self._execute_action(action)
                    if outcome:
                        history.append(outcome)

                if resp.done:
                    await self._set_state("idle")
                    return

                await asyncio.sleep(0.18)

            await self._log("system", "limit", f"Reached max steps ({self.config.max_steps_per_task})", status="paused")
            await self._set_state("idle")
        except asyncio.CancelledError:
            await self._set_state("idle")
        except Exception as exc:
            await self._log("system", "error", f"Provider error: {exc}", status="blocked")
            await self._set_state("error")
            await asyncio.sleep(0.1)
            await self._emit({"type": "error", "message": str(exc)})

    async def _execute_action(self, action: AgentAction) -> str:
        # 1. Pure overlay/meta actions (never blocked by dry-run)
        if action.kind == "annotate" and action.annotation is not None:
            await self.add_annotation(action.annotation)
            await self._log("agent", "annotate", action.summary or action.annotation.label or "Drew screen annotation")
            return f"Annotated {action.annotation.label or action.annotation.shape}"
        if action.kind == "clear_annotations":
            await self.clear_annotations()
            return "Cleared annotations"
        if action.kind == "speak":
            if action.text:
                await self._emit({"type": "speak", "text": action.text, "tts": self.config.tts_enabled})
            return ""
        if action.kind == "wait":
            await asyncio.sleep(action.wait_ms / 1000.0)
            return f"Waited {action.wait_ms}ms"
        if action.kind == "done":
            return "Done"

        # 2. Dry-run safety mode (annotate instead of clicking/typing)
        if self.config.dry_run:
            if action.x is not None and action.y is not None:
                await self.add_annotation(
                    AnnotationSpec(
                        shape="circle",
                        x=action.x,
                        y=action.y,
                        radius=0.04,
                        label=f"DRY RUN: {action.summary or action.kind}",
                        color="#f59e0b",
                        duration_ms=7000,
                    )
                )
            await self._log("safety", "dry_run", f"Simulated {action.kind}: {action.summary or action.text}", status="dry_run")
            return f"Dry-run skipped {action.kind}"

        # 3. Real-time safety check & confirmation pause
        context_label = ""
        if self.screen.mode == "sandbox" and action.x is not None and action.y is not None:
            context_label = self.screen.sandbox.describe_at(action.x, action.y)

        pause, risk_level, reason = self.safety.should_pause(
            action,
            confirm_destructive=self.config.confirm_destructive,
            context_label=context_label,
        )
        if pause and risk_level in ("medium", "high"):
            req = ApprovalRequest(action=action, risk_level=risk_level, reason=reason)
            self._pending_approval = req
            loop = asyncio.get_running_loop()
            self._approval_future = loop.create_future()
            await self._set_state("awaiting_approval")
            await self._log("safety", "confirm", f"Approval needed: {action.summary or action.kind}", detail=reason, status="paused")
            await self._emit({"type": "approval_request", "data": req.model_dump()})
            try:
                approved = await asyncio.wait_for(self._approval_future, timeout=120.0)
            except asyncio.TimeoutError:
                approved = False
            self._pending_approval = None
            if not approved or self._cancel_event.is_set():
                await self._log("safety", "blocked", f"User declined: {action.summary or action.kind}", status="blocked")
                await self._set_state("acting")
                return f"User declined {action.kind}"
            await self._log("safety", "approved", f"Approved: {action.summary or action.kind}", status="ok")
            await self._set_state("acting")

        if action.kind == "ask_confirm":
            return "Confirmed"

        # 4. Execute action with smooth Skydive-style cursor animation
        async def push_cursor(px: float, py: float) -> None:
            await self._emit({"type": "cursor", "x": px, "y": py, "clicking": False})

        if action.kind in ("move", "click", "double_click", "right_click") and action.x is not None and action.y is not None:
            await self.controller.smooth_move(
                action.x,
                action.y,
                speed=self.config.mouse_speed,
                on_cursor=push_cursor,
                is_cancelled=self._cancel_event.is_set,
            )
            if self._cancel_event.is_set():
                return "Cancelled"
            if action.kind == "move":
                return f"Moved cursor to ({action.x:.2f}, {action.y:.2f})"
            await self._emit({"type": "cursor", "x": action.x, "y": action.y, "clicking": True})
            btn = "right" if action.kind == "right_click" else action.button
            res = self.controller.click(action.x, action.y, button=btn, double=(action.kind == "double_click"))
            self._actions_executed += 1
            await self._log("agent", action.kind, action.summary or res)
            await self._push_immediate_frame()
            return res

        if action.kind == "type":
            res = self.controller.type_text(action.text)
            self._actions_executed += 1
            await self._log("agent", "type", action.summary or res, detail=action.text[:100])
            await self._push_immediate_frame()
            return res

        if action.kind == "key":
            res = self.controller.press_key(action.text or (action.keys[0] if action.keys else "enter"))
            self._actions_executed += 1
            await self._log("agent", "key", action.summary or res)
            await self._push_immediate_frame()
            return res

        if action.kind == "hotkey":
            res = self.controller.hotkey(action.keys)
            self._actions_executed += 1
            await self._log("agent", "hotkey", action.summary or res)
            await self._push_immediate_frame()
            return res

        if action.kind == "scroll":
            res = self.controller.scroll(action.scroll_dy)
            self._actions_executed += 1
            await self._log("agent", "scroll", action.summary or res)
            await self._push_immediate_frame()
            return res

        return ""

    async def _push_immediate_frame(self) -> None:
        jpeg, w, h, _diff, _ = await asyncio.to_thread(
            self.screen.capture_jpeg,
            self.config.jpeg_quality,
            1280,
        )
        b64 = base64.b64encode(jpeg).decode("ascii")
        await self._emit({"type": "frame", "data": b64, "width": w, "height": h})
