"""Pluggable vision-LLM providers (Demo, Ollama local, OpenAI-compatible, Gemini, Anthropic)."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from .capture import HitRegion, VirtualDesktopSandbox
from .config import OpenDiveConfig
from .models import AgentAction, AnnotationSpec, ProviderResponse

SYSTEM_PROMPT = """You are OpenDive, a fast, helpful, open-source real-time desktop assistant inspired by Skydive.
You continuously see screenshots of the user's screen and can act by clicking, typing, scrolling, pressing keys, or drawing screen annotations (circles, highlight rectangles, arrows, and text callouts).

ALWAYS respond with a single valid JSON object matching this schema (no markdown fences):
{
  "thought": "brief internal reasoning (1 sentence)",
  "say": "short natural spoken/on-screen update for the user",
  "done": false,
  "actions": [
    {
      "kind": "annotate" | "click" | "double_click" | "right_click" | "move" | "type" | "key" | "hotkey" | "scroll" | "wait" | "clear_annotations" | "ask_confirm" | "done",
      "x": 0.5,
      "y": 0.5,
      "text": "optional text to type",
      "keys": ["ctrl", "s"],
      "scroll_dy": -3,
      "wait_ms": 350,
      "reason": "required for ask_confirm or risky actions",
      "summary": "short human label for activity log",
      "risk_hint": "none" | "low" | "medium" | "high",
      "annotation": {
        "shape": "circle" | "rect" | "arrow" | "text" | "spotlight" | "clear",
        "x": 0.5, "y": 0.5, "x2": 0.6, "y2": 0.6,
        "radius": 0.045, "width": 0.14, "height": 0.07,
        "label": "short annotation callout",
        "duration_ms": 8000
      }
    }
  ]
}

Rules:
- All coordinates (x, y, x2, y2, radius, width, height) are normalized between 0.0 and 1.0 relative to the screenshot.
- When teaching or guiding, prefer "annotate" (circle/arrow/text) before clicking.
- For irreversible actions (deleting files, sending messages/emails, payments, privileged commands), set risk_hint="high" or emit "ask_confirm" so the user can review first.
- Keep "actions" short (1 to 3 atomic steps per turn) so the user can steer or interrupt at any time.
- When the user's goal is completely finished, emit "done": true with a brief summary in "say".
"""


def _extract_json(text: str) -> dict[str, Any]:
    """Extract the first valid JSON object from model output, tolerating fences/prose."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.I)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Scan for first balanced {...}
    start = cleaned.find("{")
    if start != -1:
        depth = 0
        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = cleaned[start : idx + 1]
                    parsed = json.loads(candidate)
                    if isinstance(parsed, dict):
                        return parsed
                    break
    raise ValueError("Model response did not contain a valid JSON object.")


def _clamp01(value: Any, default: float = 0.5) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def parse_provider_response(raw_text: str, latency_ms: int = 0, prompt_tokens: int = 0, completion_tokens: int = 0) -> ProviderResponse:
    """Safely parse raw vision-LLM text into a validated ProviderResponse."""
    data = _extract_json(raw_text)
    actions: list[AgentAction] = []
    for item in data.get("actions", []) or []:
        if not isinstance(item, dict) or "kind" not in item:
            continue
        item_copy = dict(item)
        for coord in ("x", "y", "x2", "y2"):
            if coord in item_copy and item_copy[coord] is not None:
                item_copy[coord] = _clamp01(item_copy[coord])
        ann = item_copy.get("annotation")
        if isinstance(ann, dict):
            ann_copy = dict(ann)
            for coord in ("x", "y", "x2", "y2"):
                if coord in ann_copy and ann_copy[coord] is not None:
                    ann_copy[coord] = _clamp01(ann_copy[coord])
            item_copy["annotation"] = AnnotationSpec(**ann_copy)
        try:
            actions.append(AgentAction(**item_copy))
        except Exception:
            continue
    return ProviderResponse(
        thought=str(data.get("thought", "")),
        say=str(data.get("say", "")),
        actions=actions,
        done=bool(data.get("done", False)),
        latency_ms=latency_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        raw_text=raw_text,
    )


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 45.0) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"HTTP {exc.code} from {url}: {err_body}") from exc


def list_ollama_models(base_url: str = "http://localhost:11434", timeout: float = 2.0) -> list[str]:
    """Query a local Ollama daemon for installed models without failing if offline."""
    url = f"{base_url.rstrip('/')}/api/tags"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def _user_prompt(goal: str, step: int, history: list[str], steering: list[str], config: OpenDiveConfig) -> str:
    parts = [f"Goal: {goal}", f"Step: {step}"]
    if config.custom_instructions.strip():
        parts.append(f"User custom instructions: {config.custom_instructions.strip()}")
    if history:
        parts.append("Recent actions:\n- " + "\n- ".join(history[-6:]))
    if steering:
        parts.append("LIVE STEERING FROM USER (highest priority):\n- " + "\n- ".join(steering))
    if config.dry_run:
        parts.append("Mode: DRY RUN — annotate/guide only; avoid clicking or typing.")
    parts.append("Inspect the latest screenshot and return the JSON response.")
    return "\n\n".join(parts)


async def call_ollama(
    image_bytes: bytes,
    goal: str,
    step: int,
    history: list[str],
    steering: list[str],
    config: OpenDiveConfig,
) -> ProviderResponse:
    t0 = time.perf_counter()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    url = f"{config.base_url.rstrip('/')}/api/chat"
    payload = {
        "model": config.model or "qwen2.5vl:7b",
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": _user_prompt(goal, step, history, steering, config),
                "images": [b64],
            },
        ],
    }
    data = await asyncio.to_thread(_http_post_json, url, payload, None, 60.0)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    text = data.get("message", {}).get("content", "")
    return parse_provider_response(
        text,
        latency_ms=latency_ms,
        prompt_tokens=int(data.get("prompt_eval_count", 0) or 0),
        completion_tokens=int(data.get("eval_count", 0) or 0),
    )


async def call_openai_compat(
    image_bytes: bytes,
    goal: str,
    step: int,
    history: list[str],
    steering: list[str],
    config: OpenDiveConfig,
) -> ProviderResponse:
    t0 = time.perf_counter()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    base = (config.base_url or "https://api.openai.com/v1").rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    headers = {}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    payload = {
        "model": config.model or "gpt-4o-mini",
        "temperature": 0.1,
        "max_tokens": 700,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _user_prompt(goal, step, history, steering, config)},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "auto"}},
                ],
            },
        ],
    }
    data = await asyncio.to_thread(_http_post_json, url, payload, headers, 45.0)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    choice = (data.get("choices") or [{}])[0]
    text = choice.get("message", {}).get("content", "")
    usage = data.get("usage") or {}
    return parse_provider_response(
        text,
        latency_ms=latency_ms,
        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
        completion_tokens=int(usage.get("completion_tokens", 0) or 0),
    )


async def call_gemini(
    image_bytes: bytes,
    goal: str,
    step: int,
    history: list[str],
    steering: list[str],
    config: OpenDiveConfig,
) -> ProviderResponse:
    if not config.api_key:
        raise RuntimeError("Gemini API key is missing. Add it in Settings or switch to Ollama / Demo.")
    t0 = time.perf_counter()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    model = config.model or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={config.api_key}"
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [
            {
                "parts": [
                    {"text": _user_prompt(goal, step, history, steering, config)},
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    data = await asyncio.to_thread(_http_post_json, url, payload, None, 45.0)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts)
    usage = data.get("usageMetadata") or {}
    return parse_provider_response(
        text,
        latency_ms=latency_ms,
        prompt_tokens=int(usage.get("promptTokenCount", 0) or 0),
        completion_tokens=int(usage.get("candidatesTokenCount", 0) or 0),
    )


async def call_anthropic(
    image_bytes: bytes,
    goal: str,
    step: int,
    history: list[str],
    steering: list[str],
    config: OpenDiveConfig,
) -> ProviderResponse:
    if not config.api_key:
        raise RuntimeError("Anthropic API key is missing. Add it in Settings or switch to Ollama / Demo.")
    t0 = time.perf_counter()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": config.api_key,
        "anthropic-version": "2023-06-01",
    }
    payload = {
        "model": config.model or "claude-sonnet-4-20250514",
        "max_tokens": 700,
        "system": SYSTEM_PROMPT,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/jpeg", "data": b64},
                    },
                    {"type": "text", "text": _user_prompt(goal, step, history, steering, config)},
                ],
            }
        ],
    }
    data = await asyncio.to_thread(_http_post_json, url, payload, headers, 45.0)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    blocks = data.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    usage = data.get("usage") or {}
    return parse_provider_response(
        text,
        latency_ms=latency_ms,
        prompt_tokens=int(usage.get("input_tokens", 0) or 0),
        completion_tokens=int(usage.get("output_tokens", 0) or 0),
    )


def _center(regions: dict[str, HitRegion], rid: str, fallback: tuple[float, float] = (0.5, 0.5)) -> tuple[float, float]:
    reg = regions.get(rid)
    return reg.center() if reg else fallback


def _circle_action(x: float, y: float, label: str, radius: float = 0.042, duration_ms: int = 8500) -> AgentAction:
    return AgentAction(
        kind="annotate",
        summary=f"Highlight: {label}",
        annotation=AnnotationSpec(
            shape="circle",
            x=x,
            y=y,
            radius=radius,
            label=label,
            duration_ms=duration_ms,
        ),
    )


def _arrow_action(x: float, y: float, label: str, duration_ms: int = 9000) -> AgentAction:
    return AgentAction(
        kind="annotate",
        summary=f"Callout: {label}",
        annotation=AnnotationSpec(
            shape="arrow",
            x=max(0.06, x - 0.11),
            y=max(0.08, y - 0.11),
            x2=x,
            y2=y,
            label=label,
            duration_ms=duration_ms,
        ),
    )


async def call_demo(
    sandbox: VirtualDesktopSandbox,
    goal: str,
    step: int,
    steering: list[str],
    config: OpenDiveConfig,
) -> ProviderResponse:
    """Built-in free interactive Demo agent that inspects VirtualDesktopSandbox live."""
    t0 = time.perf_counter()
    await asyncio.sleep(0.24)  # Realistic snappy latency (~240ms)
    regions = sandbox.get_regions()
    low = (steering[-1] if steering else goal).lower()

    # Dynamic color customization (just like Skydive's customizable overlay text)
    for cname, hex_col in [
        ("amber", "#f59e0b"),
        ("orange", "#f97316"),
        ("green", "#34d399"),
        ("emerald", "#10b981"),
        ("rose", "#fb7185"),
        ("red", "#ef4444"),
        ("sky", "#38bdf8"),
        ("blue", "#60a5fa"),
        ("white", "#f8fafc"),
    ]:
        if "color" in low and cname in low:
            config.annotation_accent_color = hex_col
            return ProviderResponse(
                thought=f"User asked to restyle overlay accent to {cname}.",
                say=f"Updated screen annotations to {cname} ({hex_col}).",
                actions=[
                    AgentAction(
                        kind="annotate",
                        summary=f"Set overlay color to {cname}",
                        annotation=AnnotationSpec(
                            shape="text",
                            x=0.5,
                            y=0.14,
                            label=f"Overlay color set to {cname.title()}",
                            color=hex_col,
                            duration_ms=6000,
                        ),
                    )
                ],
                done=True,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

    # Scenario 1: Circle / point out Save button
    if any(k in low for k in ("circle", "save button", "where is save", "point")):
        sx, sy = _center(regions, "sheets_save", (0.5, 0.18))
        return ProviderResponse(
            thought="Highlighting the Save button on the Sheets toolbar.",
            say="There it is — I circled the Save button in the top-right corner of Sheets.",
            actions=[
                _circle_action(sx, sy, "Save button", radius=0.042),
                _arrow_action(sx, sy, "Click here to save"),
            ],
            done=True,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Scenario 2: Format spreadsheet & calculate totals
    if any(k in low for k in ("spreadsheet", "format", "auto-sum", "sum", "total", "sheet")):
        if step == 1:
            fx, fy = _center(regions, "dock_sheets", (0.39, 0.94))
            return ProviderResponse(
                thought="Focus Sheets window first before running Format.",
                say="Opening Sheets so we can format the campaign table and calculate totals.",
                actions=[
                    AgentAction(kind="click", x=fx, y=fy, summary="Focus Sheets"),
                    _circle_action(*_center(regions, "sheets_format", (0.21, 0.18)), "1 · Format table", radius=0.04),
                ],
                done=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        if step == 2:
            tx, ty = _center(regions, "sheets_format", (0.21, 0.18))
            return ProviderResponse(
                thought="Applying clean number and header formatting.",
                say="Applying crisp table formatting now.",
                actions=[
                    AgentAction(kind="click", x=tx, y=ty, summary="Click Format"),
                ],
                done=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        if step == 3:
            ax, ay = _center(regions, "sheets_autosum", (0.13, 0.18))
            return ProviderResponse(
                thought="Running Auto-Sum to populate the Total row.",
                say="Calculating totals with Auto-Sum — watch the Total row update live.",
                actions=[
                    _circle_action(ax, ay, "2 · Auto-Sum", radius=0.042),
                    AgentAction(kind="click", x=ax, y=ay, summary="Click Auto-Sum"),
                ],
                done=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        sx, sy = _center(regions, "sheets_save", (0.5, 0.18))
        return ProviderResponse(
            thought="Saving the updated spreadsheet and finishing.",
            say="All set! Formatted the table, calculated totals (4,820 signups, 1,340 paid), and saved.",
            actions=[
                AgentAction(kind="click", x=sx, y=sy, summary="Click Save"),
                _circle_action(sx, sy, "Saved ✓", radius=0.044, duration_ms=5500),
            ],
            done=True,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Scenario 3: Teach me layer masks (visual overlay coaching!)
    if any(k in low for k in ("mask", "teach", "canvas", "studio", "layer")):
        if step == 1:
            dx, dy = _center(regions, "dock_studio", (0.50, 0.94))
            return ProviderResponse(
                thought="Bringing Canvas Studio to the front to teach layer masks.",
                say="Switching to Canvas Studio — I'll circle the mask controls step by step.",
                actions=[AgentAction(kind="click", x=dx, y=dy, summary="Open Canvas Studio")],
                done=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        mx, my = _center(regions, "studio_mask_btn", (0.52, 0.72))
        lx, ly = _center(regions, "layer_2", (0.86, 0.44))
        if config.dry_run or "teach" in low or "how" in low:
            return ProviderResponse(
                thought="Annotating Add Mask and the Layer Mask layer without mutating.",
                say="Step 1: Click 'Add Mask' at the bottom left. Step 2: Toggle 'Layer Mask' in the panel on the right to preview the spotlight crop.",
                actions=[
                    _circle_action(mx, my, "1 · Add Mask", radius=0.045, duration_ms=12000),
                    _circle_action(lx, ly, "2 · Toggle Layer Mask", radius=0.055, duration_ms=12000),
                ],
                done=True,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        return ProviderResponse(
            thought="Applying the Layer Mask in Canvas Studio.",
            say="Applying the Layer Mask to your hero banner now.",
            actions=[
                _circle_action(mx, my, "Applying Mask", radius=0.045),
                AgentAction(kind="click", x=mx, y=my, summary="Click Add Mask"),
            ],
            done=True,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Scenario 4: Safety approval demo (delete drafts)
    if any(k in low for k in ("delete", "clean up", "draft", "remove", "safety")):
        if step == 1:
            dx, dy = _center(regions, "dock_studio", (0.50, 0.94))
            return ProviderResponse(
                thought="Focus Canvas Studio so Delete Drafts button is visible.",
                say="Opening Canvas Studio to inspect the old draft files.",
                actions=[AgentAction(kind="click", x=dx, y=dy, summary="Focus Canvas Studio")],
                done=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        bx, by = _center(regions, "studio_delete_drafts", (0.86, 0.72))
        return ProviderResponse(
            thought="Deleting 12 draft files is irreversible; flagging high risk for safety review.",
            say="Found 12 old drafts in Canvas Studio. Pausing for your approval before deleting them.",
            actions=[
                _circle_action(bx, by, "Needs Approval", radius=0.055),
                AgentAction(
                    kind="click",
                    x=bx,
                    y=by,
                    summary="Delete 12 old drafts",
                    reason="Irreversible deletion of 12 draft files in Canvas Studio",
                    risk_hint="high",
                ),
            ],
            done=True,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Scenario 5: Notes typing + medium-risk send confirmation
    if any(k in low for k in ("note", "write", "type", "send", "update", "email", "message")):
        if step == 1:
            dx, dy = _center(regions, "dock_notes", (0.61, 0.94))
            return ProviderResponse(
                thought="Opening Quick Notes and typing the launch summary.",
                say="Focusing Quick Notes and adding a quick summary line.",
                actions=[
                    AgentAction(kind="click", x=dx, y=dy, summary="Focus Quick Notes"),
                    AgentAction(kind="type", text="\n- OpenDive check: ready to ship!", summary="Type launch status"),
                ],
                done=False,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        sbx, sby = _center(regions, "notes_send_btn", (0.14, 0.82))
        return ProviderResponse(
            thought="Sending an external update requires user confirmation.",
            say="Added the line to Quick Notes. Ready to send — please confirm first.",
            actions=[
                _circle_action(sbx, sby, "Confirm Send", radius=0.045),
                AgentAction(
                    kind="click",
                    x=sbx,
                    y=sby,
                    summary="Send Update to #launch-team",
                    reason="External message send to #launch-team",
                    risk_hint="medium",
                ),
            ],
            done=True,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Helpful default: circle key controls across the sandbox desktop
    ax, ay = _center(regions, "sheets_autosum", (0.13, 0.18))
    mx, my = _center(regions, "studio_mask_btn", (0.52, 0.72))
    return ProviderResponse(
        thought="Highlighting interactive controls in response to general prompt.",
        say=f"I'm watching the screen live in Demo mode. Try: 'Format spreadsheet totals', 'Teach me layer masks', 'Clean up old drafts', or switch to Ollama / Gemini / OpenAI in Settings for full vision control.",
        actions=[
            _circle_action(ax, ay, "Sheets · Auto-Sum", radius=0.042, duration_ms=9000),
            _circle_action(mx, my, "Studio · Add Mask", radius=0.042, duration_ms=9000),
        ],
        done=True,
        latency_ms=int((time.perf_counter() - t0) * 1000),
    )


async def plan_next_step(
    config: OpenDiveConfig,
    image_bytes: bytes,
    sandbox: VirtualDesktopSandbox,
    goal: str,
    step: int,
    history: list[str],
    steering: list[str],
) -> ProviderResponse:
    """Dispatch observation to the configured vision-LLM provider."""
    if config.provider == "demo":
        return await call_demo(sandbox, goal, step, steering, config)
    if config.provider == "ollama":
        return await call_ollama(image_bytes, goal, step, history, steering, config)
    if config.provider == "openai_compat":
        return await call_openai_compat(image_bytes, goal, step, history, steering, config)
    if config.provider == "gemini":
        return await call_gemini(image_bytes, goal, step, history, steering, config)
    if config.provider == "anthropic":
        return await call_anthropic(image_bytes, goal, step, history, steering, config)
    raise RuntimeError(f"Unknown provider: {config.provider}")
