"""CLI entrypoint for launching OpenDive."""

from __future__ import annotations

import argparse

import uvicorn

from .config import OpenDiveConfig
from .server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="opendive",
        description="OpenDive — free, open-source real-time voice, vision, annotation & computer-use assistant.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument(
        "--provider",
        choices=["demo", "ollama", "openai_compat", "gemini", "anthropic"],
        default=None,
        help="Vision-LLM provider (default: demo or OPENDIVE_PROVIDER)",
    )
    parser.add_argument("--model", default=None, help="Model name (e.g. qwen2.5vl:7b, gemini-2.5-flash)")
    parser.add_argument("--base-url", default=None, help="Base URL for Ollama or OpenAI-compatible servers")
    parser.add_argument("--mode", choices=["sandbox", "os"], default=None, help="Capture mode (default: sandbox)")
    parser.add_argument("--fps", type=float, default=None, help="Target screen capture FPS (1-20)")
    parser.add_argument("--dry-run", action="store_true", help="Annotate only; never click or type")
    args = parser.parse_args()

    cfg = OpenDiveConfig()
    if args.provider:
        cfg.provider = args.provider
    if args.model:
        cfg.model = args.model
    if args.base_url:
        cfg.base_url = args.base_url
    if args.mode:
        cfg.capture_mode = args.mode
    if args.fps:
        cfg.target_fps = args.fps
    if args.dry_run:
        cfg.dry_run = True

    app = create_app(cfg)
    print(f"\n  OpenDive Live Studio  ->  http://{args.host}:{args.port}")
    print(f"  Provider: {cfg.provider} | Mode: {cfg.capture_mode} | Dry-run: {cfg.dry_run}\n")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
