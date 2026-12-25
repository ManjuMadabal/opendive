"""FastAPI + WebSocket real-time server for OpenDive Live Studio."""

from __future__ import annotations

import asyncio
import json
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import OpenDiveAgent
from .config import OpenDiveConfig
from .models import AnnotationSpec
from .providers import list_ollama_models

STATIC_DIR = Path(__file__).parent / "static"

# Optional offline local speech-to-text
try:
    from faster_whisper import WhisperModel  # type: ignore
except ImportError:  # pragma: no cover
    WhisperModel = None


class ConnectionHub:
    """Manages active WebSocket studio clients."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        raw = json.dumps(payload)
        dead: list[WebSocket] = []
        async with self._lock:
            targets = list(self._clients)
        for ws in targets:
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._clients.discard(ws)


class GoalPayload(BaseModel):
    text: str
    source: str = "text"


class ApprovalPayload(BaseModel):
    id: str = ""
    approved: bool


class SandboxEventPayload(BaseModel):
    kind: str  # click | type | key | scroll | reset
    x: float | None = None
    y: float | None = None
    text: str = ""
    dy: int = 0


def create_app(config: OpenDiveConfig | None = None) -> FastAPI:
    cfg = config or OpenDiveConfig()
    agent = OpenDiveAgent(cfg)
    hub = ConnectionHub()
    agent.set_broadcaster(hub.broadcast)
    whisper_model_cache: dict[str, Any] = {"instance": None}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await agent.start_stream()
        try:
            yield
        finally:
            await agent.stop_stream()

    app = FastAPI(title="OpenDive", version="0.1.0", lifespan=lifespan)
    app.state.agent = agent
    app.state.hub = hub

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "name": "OpenDive",
            "version": "0.1.0",
            "os_capture_available": agent.screen.os_capture_available(),
            "whisper_available": WhisperModel is not None,
            "state": agent.state,
        }

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return {
            "config": agent.config.public_dict(),
            "telemetry": agent.telemetry().model_dump(),
            "os_capture_available": agent.screen.os_capture_available(),
            "whisper_available": WhisperModel is not None,
        }

    @app.post("/api/config")
    async def update_config(patch: dict[str, Any]) -> dict[str, Any]:
        allowed = set(OpenDiveConfig.model_fields.keys())
        current = agent.config.model_dump()
        for key, value in patch.items():
            if key not in allowed:
                continue
            # Keep existing API key if UI leaves blank placeholder
            if key == "api_key" and value == "":
                continue
            current[key] = value
        updated = OpenDiveConfig(**current)
        agent.config = updated
        agent.screen.mode = updated.capture_mode
        await hub.broadcast({"type": "config", "data": updated.public_dict()})
        await hub.broadcast({"type": "telemetry", "data": agent.telemetry().model_dump()})
        return {"config": updated.public_dict(), "telemetry": agent.telemetry().model_dump()}

    @app.get("/api/providers/ollama")
    async def detect_ollama(base_url: str | None = None) -> dict[str, Any]:
        target = base_url or agent.config.base_url or "http://localhost:11434"
        models = await asyncio.to_thread(list_ollama_models, target)
        return {"reachable": len(models) > 0, "base_url": target, "models": models}

    @app.post("/api/goal")
    async def post_goal(payload: GoalPayload) -> dict[str, Any]:
        await agent.submit_goal(payload.text, source=payload.source)
        return {"ok": True, "state": agent.state}

    @app.post("/api/stop")
    async def post_stop() -> dict[str, Any]:
        await agent.emergency_stop("Stopped via API")
        return {"ok": True, "state": agent.state}

    @app.post("/api/approval")
    async def post_approval(payload: ApprovalPayload) -> dict[str, Any]:
        ok = await agent.resolve_approval(payload.id, payload.approved)
        return {"ok": ok}

    @app.post("/api/annotations")
    async def post_annotation(spec: AnnotationSpec) -> dict[str, Any]:
        await agent.add_annotation(spec)
        return {"ok": True, "id": spec.id}

    @app.delete("/api/annotations")
    async def delete_annotations() -> dict[str, Any]:
        await agent.clear_annotations()
        return {"ok": True}

    @app.get("/api/timeline")
    async def get_timeline() -> dict[str, Any]:
        return {"items": [e.model_dump() for e in agent.safety.get_log()]}

    @app.delete("/api/timeline")
    async def clear_timeline() -> dict[str, Any]:
        agent.safety.clear_log()
        return {"ok": True}

    @app.post("/api/sandbox/event")
    async def sandbox_event(evt: SandboxEventPayload) -> dict[str, Any]:
        if evt.kind == "reset":
            agent.screen.sandbox.reset()
            await agent.clear_annotations()
            await agent._push_immediate_frame()
            return {"ok": True, "message": "Sandbox reset"}
        if evt.kind == "click" and evt.x is not None and evt.y is not None:
            await agent.user_took_over("click")
            msg = agent.screen.sandbox.click(evt.x, evt.y)
            await agent._push_immediate_frame()
            return {"ok": True, "message": msg}
        if evt.kind == "type" and evt.text:
            await agent.user_took_over("typing")
            agent.screen.sandbox.type_text(evt.text)
            await agent._push_immediate_frame()
            return {"ok": True, "message": "Typed"}
        if evt.kind == "key" and evt.text:
            await agent.user_took_over("key")
            agent.screen.sandbox.press_key(evt.text)
            await agent._push_immediate_frame()
            return {"ok": True, "message": "Key pressed"}
        if evt.kind == "scroll":
            agent.screen.sandbox.scroll(evt.dy)
            await agent._push_immediate_frame()
            return {"ok": True, "message": "Scrolled"}
        return {"ok": False, "message": "Unsupported sandbox event"}

    @app.post("/api/stt")
    async def transcribe_audio(file: UploadFile = File(...)) -> JSONResponse:
        if WhisperModel is None:
            return JSONResponse(
                status_code=501,
                content={
                    "ok": False,
                    "error": "faster-whisper is not installed. Use browser Web Speech API or run `pip install faster-whisper`.",
                },
            )
        suffix = Path(file.filename or "audio.webm").suffix or ".webm"
        data = await file.read()
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
            tmp.write(data)
            tmp.flush()
            if whisper_model_cache["instance"] is None:
                whisper_model_cache["instance"] = await asyncio.to_thread(
                    WhisperModel, "base", compute_type="int8"
                )
            model = whisper_model_cache["instance"]

            def _run() -> str:
                segments, _ = model.transcribe(tmp.name, vad_filter=True)
                return " ".join(seg.text.strip() for seg in segments).strip()

            text = await asyncio.to_thread(_run)
        return JSONResponse({"ok": True, "text": text})

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await hub.connect(ws)
        try:
            # Send initial snapshot so UI populates instantaneously
            await ws.send_text(
                json.dumps(
                    {
                        "type": "init",
                        "config": agent.config.public_dict(),
                        "telemetry": agent.telemetry().model_dump(),
                        "timeline": [e.model_dump() for e in agent.safety.get_log()],
                        "annotations": agent.active_annotations(),
                        "os_capture_available": agent.screen.os_capture_available(),
                        "whisper_available": WhisperModel is not None,
                    }
                )
            )
            # Push immediate desktop frame
            jpeg, w, h, _diff, _ = await asyncio.to_thread(
                agent.screen.capture_jpeg,
                agent.config.jpeg_quality,
                1280,
            )
            import base64

            await ws.send_text(
                json.dumps(
                    {
                        "type": "frame",
                        "data": base64.b64encode(jpeg).decode("ascii"),
                        "width": w,
                        "height": h,
                    }
                )
            )

            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                mtype = msg.get("type")
                if mtype == "goal":
                    await agent.submit_goal(str(msg.get("text", "")), source=str(msg.get("source", "text")))
                elif mtype == "stop":
                    await agent.emergency_stop(str(msg.get("reason", "Stopped by user")))
                elif mtype == "esc_tap":
                    if agent.safety.register_escape_press():
                        await agent.emergency_stop("Double-Esc kill switch triggered")
                elif mtype == "approval":
                    await agent.resolve_approval(str(msg.get("id", "")), bool(msg.get("approved", False)))
                elif mtype == "clear_annotations":
                    await agent.clear_annotations()
                elif mtype == "user_takeover":
                    await agent.user_took_over(str(msg.get("event", "pointer")))
                elif mtype == "sandbox_click":
                    await agent.user_took_over("click")
                    agent.screen.sandbox.click(float(msg.get("x", 0.5)), float(msg.get("y", 0.5)))
                    await agent._push_immediate_frame()
                elif mtype == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            await hub.disconnect(ws)

    return app
