# OpenDive

A **free, MIT-licensed open-source alternative to OpenAI Skydive** — real-time voice, live screen vision, animated screen annotations, smooth cursor control, mid-task steering, and safety-first computer use that runs on **Linux, macOS, and Windows**.

Use it at **\$0/month** with local open-weight vision models (**Ollama**: `qwen2.5vl`, `llama3.2-vision`, `gemma3`), with the built-in interactive **Demo Sandbox** (zero setup), or bring your own key (**OpenRouter**, **LM Studio**, **vLLM**, **Gemini**, **OpenAI**, **Anthropic**).

---

## What It Includes

| Feature | How OpenDive Implements It |
|---|---|
| **Continuous Live Screen Feed** | High-FPS capture via `mss` (fallback `scrot`) + perceptual frame diffing so unchanged frames are skipped |
| **Voice + Text Collaboration** | Switch freely between browser Web Speech API (zero install), optional local `faster-whisper` STT, and text |
| **Live Screen Annotations** | Animated SVG circles, highlight boxes, directional arrows, and customizable coaching callout badges + optional native OS overlay (`opendive.overlay`) |
| **Smooth Computer Control** | Cross-platform `pynput` / `pyautogui` / `xdotool` backend with cubic-bezier cursor animation & configurable speed (`0.25×`–`3.0×`) |
| **Mid-Task Steering** | Send a new voice/text instruction while the agent is acting to adjust course immediately |
| **Safety Stack** | Real-time risk classifier (pauses before deleting, sending, paying, or privileged shell commands), **double-`Esc` emergency kill switch**, **user-always-wins** pointer takeover, and **dry-run (annotate only)** mode |
| **Privacy by Default** | Zero-retention toggle keeps screenshots, video frames, and raw audio in memory only — never written to disk |
| **Interactive Sandbox** | Built-in 1280×720 virtual desktop (Sheets, Canvas Studio, Quick Notes) so you can safely test everything before giving OS control |

---

## Quick Start

### One-Click Desktop App (Recommended)

Opens **OpenDive** in its own chromeless native app window (uses `pywebview` if installed, or Chromium/Chrome/Edge `--app` mode, or your default browser) and automatically manages setup and shutdown:

- **macOS / Linux:**
  ```bash
  ./scripts/run.sh
  ```
- **Windows:**
  Double-click `scripts\run.bat` (or run it in Command Prompt).

### Build a Standalone Executable (No Python Needed)

```bash
pip install -r requirements.txt pyinstaller
python packaging/build_desktop.py
```

Outputs `dist/OpenDive` (Linux), `dist/OpenDive.app` (macOS), or `dist/OpenDive.exe` (Windows). Tagging `v*` on GitHub automatically triggers cross-platform release builds via GitHub Actions.

### 1. Run Manually (Sandbox Demo Mode — \$0, No API Key Required)

```bash
pip install -r requirements.txt
python3 -m opendive
```

Open **http://127.0.0.1:8765** and try clicking a chip or speaking:
- `"Format spreadsheet totals"` — watches it click Format, Auto-Sum, and Save with live circles
- `"Teach me layer masks"` — draws step-by-step teaching overlays without mutating
- `"Circle the Save button"` — draws an animated circle + directional arrow
- `"Clean up old drafts"` — triggers the **Safety Approval** pause card before deleting
- `"Change annotation color to emerald"` — restyles screen overlays live

> **Privacy:** Non-secret preferences (provider, FPS, cursor speed, overlay colors, custom instructions) persist locally in `~/.opendive/settings.json`. API keys, screenshots, video frames, and audio are **never** written to disk.

### 2. Full Free Local Setup (Ollama + Real OS Control)

Install optional desktop control packages:

```bash
pip install mss pynput pyautogui
```

Pull a local vision model with [Ollama](https://ollama.com):

```bash
ollama pull qwen2.5vl:7b
python3 -m opendive --provider ollama --model qwen2.5vl:7b --mode os
```

*(Or click **Settings → Detect local Ollama models** inside the Web Studio UI.)*

### 3. Optional Native Transparent OS Annotation Overlay

To draw circles, arrows, and callout badges directly on top of your real desktop apps outside the browser:

```bash
pip install websocket-client
python3 -m opendive.overlay --ws ws://127.0.0.1:8765/ws
```

### 4. Optional Offline Voice Transcription (`faster-whisper`)

```bash
pip install faster-whisper pyttsx3
```

---

## CLI Options

```text
python3 -m opendive [options]

  --host HOST        Bind host (default: 127.0.0.1)
  --port PORT        Bind port (default: 8765)
  --provider NAME    demo | ollama | openai_compat | gemini | anthropic
  --model MODEL      Model ID (e.g., qwen2.5vl:7b, gemini-2.5-flash)
  --base-url URL     Base URL for Ollama, LM Studio, vLLM, or OpenRouter
  --mode MODE        sandbox | os (default: sandbox)
  --fps FPS          Target live screen capture FPS (1-20)
  --dry-run          Observe and annotate only; never click or type
```

---

## Architecture

```text
opendive/
├── config.py        # Pydantic runtime config (provider, FPS, speed, safety, overlay theme)
├── models.py        # Normalized action, annotation, approval & telemetry schemas
├── safety.py        # Risk classifier, double-Esc kill switch, zero-retention text log
├── capture.py       # mss / scrot capture + perceptual diff + VirtualDesktopSandbox
├── controller.py    # Cubic-bezier cursor motion + pynput / pyautogui / xdotool backends
├── providers.py     # Demo, Ollama, OpenAI-compatible, Gemini & Anthropic vision adapters
├── agent.py         # Real-time streaming AgentLoop with steering & approval futures
├── overlay.py       # Native always-on-top transparent Tkinter annotation overlay
├── server.py        # FastAPI + WebSocket real-time hub + /api/stt hook
└── static/          # OpenDive Live Studio UI (vanilla HTML, CSS, JS + SVG overlays)
```

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

MIT License — completely free to use, modify, fork, and distribute.
