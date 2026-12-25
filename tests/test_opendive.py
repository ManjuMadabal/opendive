"""Unit and integration tests for OpenDive."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import unittest
import urllib.request

import uvicorn
import websocket

from opendive.agent import OpenDiveAgent
from opendive.capture import VirtualDesktopSandbox
from opendive.config import OpenDiveConfig
from opendive.controller import bezier_path
from opendive.models import AgentAction, AnnotationSpec
from opendive.providers import parse_provider_response
from opendive.safety import SafetyGuard
from opendive.server import create_app


class TestSafetyAndParsing(unittest.TestCase):
    def test_high_risk_command_paused(self) -> None:
        guard = SafetyGuard()
        act = AgentAction(kind="type", text="rm -rf /important")
        pause, level, reason = guard.should_pause(act, confirm_destructive=True)
        self.assertTrue(pause)
        self.assertEqual(level, "high")
        self.assertTrue(len(reason) > 0)

    def test_medium_risk_send_paused_and_skipped_when_disabled(self) -> None:
        guard = SafetyGuard()
        act = AgentAction(kind="click", x=0.2, y=0.8, summary="Send Update email")
        pause, level, _ = guard.should_pause(act, confirm_destructive=True)
        self.assertTrue(pause)
        self.assertEqual(level, "medium")

        pause_off, _, _ = guard.should_pause(act, confirm_destructive=False)
        self.assertFalse(pause_off)

    def test_safe_annotation_never_paused(self) -> None:
        guard = SafetyGuard()
        act = AgentAction(
            kind="annotate",
            annotation=AnnotationSpec(shape="circle", x=0.5, y=0.5, label="Here"),
        )
        pause, level, _ = guard.should_pause(act, confirm_destructive=True)
        self.assertFalse(pause)
        self.assertEqual(level, "none")

    def test_double_escape_kill_switch(self) -> None:
        guard = SafetyGuard()
        self.assertFalse(guard.register_escape_press(now=10.0))
        self.assertTrue(guard.register_escape_press(now=10.4))
        self.assertTrue(guard.emergency_stopped)
        guard.reset_stop()
        self.assertFalse(guard.emergency_stopped)
        self.assertFalse(guard.register_escape_press(now=20.0))
        self.assertFalse(guard.register_escape_press(now=22.5))

    def test_parse_provider_response_handles_fences_and_clamps_coords(self) -> None:
        raw = """Here is the plan:
```json
{
  "thought": "Circle save button",
  "say": "Found it!",
  "done": true,
  "actions": [
    {"kind": "click", "x": 1.4, "y": -0.2, "summary": "Save"},
    {"kind": "annotate", "annotation": {"shape": "circle", "x": 0.5, "y": 0.5, "label": "Look"}}
  ]
}
```
"""
        resp = parse_provider_response(raw, latency_ms=123)
        self.assertTrue(resp.done)
        self.assertEqual(resp.latency_ms, 123)
        self.assertEqual(len(resp.actions), 2)
        self.assertEqual(resp.actions[0].x, 1.0)
        self.assertEqual(resp.actions[0].y, 0.0)
        self.assertEqual(resp.actions[1].annotation.label, "Look")

    def test_bezier_path_endpoints(self) -> None:
        pts = bezier_path(0.1, 0.2, 0.8, 0.7, steps=10)
        self.assertEqual(len(pts), 10)
        self.assertAlmostEqual(pts[-1][0], 0.8, places=4)
        self.assertAlmostEqual(pts[-1][1], 0.7, places=4)


class TestSandboxAndAgent(unittest.TestCase):
    def test_sandbox_interactive_clicks(self) -> None:
        sb = VirtualDesktopSandbox()
        sb.render()
        regions = sb.get_regions()
        self.assertIn("sheets_autosum", regions)
        ax, ay = regions["sheets_autosum"].center()
        res = sb.click(ax, ay)
        self.assertIn("Auto-Sum", res)
        self.assertTrue(sb.state.sheet_summed)

        sb.click(*regions["sheets_save"].center())
        self.assertTrue(sb.state.sheet_saved)

        sb.click(*regions["dock_studio"].center())
        self.assertEqual(sb.state.active_window, "studio")

        sb.click(*sb.get_regions()["studio_mask_btn"].center())
        self.assertTrue(sb.state.studio_mask_applied)

    def test_agent_circle_and_safety_approval_flow(self) -> None:
        async def _run() -> None:
            events: list[dict] = []
            cfg = OpenDiveConfig(provider="demo", capture_mode="sandbox", mouse_speed=3.0)
            agent = OpenDiveAgent(cfg)

            async def capture_ev(payload: dict) -> None:
                events.append(payload)

            agent.set_broadcaster(capture_ev)

            # Test annotation goal
            await agent.submit_goal("Circle the Save button")
            await asyncio.sleep(0.55)
            ann_events = [e for e in events if e.get("type") == "annotation"]
            self.assertGreaterEqual(len(ann_events), 1)

            # Test high-risk approval pause & deny
            events.clear()
            await agent.submit_goal("Clean up old drafts")
            for _ in range(30):
                if any(e.get("type") == "approval_request" for e in events):
                    break
                await asyncio.sleep(0.1)
            approvals = [e for e in events if e.get("type") == "approval_request"]
            self.assertEqual(len(approvals), 1)
            apr_id = approvals[0]["data"]["id"]
            self.assertEqual(agent.state, "awaiting_approval")
            ok = await agent.resolve_approval(apr_id, approved=False)
            self.assertTrue(ok)
            await asyncio.sleep(0.25)
            # Drafts MUST still be intact after deny!
            self.assertEqual(agent.screen.sandbox.state.studio_drafts_count, 12)

        asyncio.run(_run())


class TestServerAPI(unittest.TestCase):
    def test_rest_and_websocket(self) -> None:
        # Pick free ephemeral port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        app = create_app(OpenDiveConfig(provider="demo", capture_mode="sandbox"))
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"{base}/api/health", timeout=0.5) as resp:
                        if resp.status == 200:
                            break
                except Exception:
                    time.sleep(0.1)

            with urllib.request.urlopen(f"{base}/api/health", timeout=2.0) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read().decode())["ok"])

            with urllib.request.urlopen(f"{base}/", timeout=2.0) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("OpenDive", resp.read().decode())

            req = urllib.request.Request(
                f"{base}/api/config",
                data=json.dumps({"mouse_speed": 1.5, "dry_run": True}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                data = json.loads(resp.read().decode())
                self.assertEqual(data["config"]["mouse_speed"], 1.5)
                self.assertTrue(data["config"]["dry_run"])

            # API key must never be leaked back
            req_key = urllib.request.Request(
                f"{base}/api/config",
                data=json.dumps({"api_key": "sk-test-secret"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_key, timeout=2.0) as resp:
                data = json.loads(resp.read().decode())
                self.assertEqual(data["config"]["api_key"], "")
                self.assertTrue(data["config"]["has_api_key"])

            ws = websocket.create_connection(f"ws://127.0.0.1:{port}/ws", timeout=3.0)
            try:
                init_msg = json.loads(ws.recv())
                self.assertEqual(init_msg["type"], "init")
                frame_msg = None
                for _ in range(10):
                    candidate = json.loads(ws.recv())
                    if candidate.get("type") == "frame":
                        frame_msg = candidate
                        break
                self.assertIsNotNone(frame_msg)
                self.assertGreater(len(frame_msg["data"]), 1000)
            finally:
                ws.close()
        finally:
            server.should_exit = True
            thread.join(timeout=3.0)


if __name__ == "__main__":
    unittest.main()
