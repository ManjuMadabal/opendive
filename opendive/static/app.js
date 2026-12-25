/* OpenDive Live Studio — Real-Time WebSocket Client, Annotations & Voice */

(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const STAGE_W = 1280;
  const STAGE_H = 720;

  // DOM refs
  const $ = (id) => document.getElementById(id);
  const screenImg = $("screen-img");
  const screenStage = $("screen-stage");
  const streamOverlayMsg = $("stream-overlay-msg");
  const annGroup = $("annotation-group");
  const aiCursor = $("ai-cursor");
  const captionBar = $("caption-bar");
  const captionText = $("caption-text");
  const captionClose = $("caption-close");
  const approvalCard = $("approval-card");
  const approvalRisk = $("approval-risk");
  const approvalDesc = $("approval-desc");
  const btnApproveYes = $("btn-approve-yes");
  const btnApproveNo = $("btn-approve-no");

  const statusBadge = $("status-badge");
  const statusText = $("status-text");
  const metricFps = $("metric-fps");
  const metricLatency = $("metric-latency");
  const metricProvider = $("metric-provider");

  const modeSandboxBtn = $("mode-sandbox-btn");
  const modeOsBtn = $("mode-os-btn");
  const btnClearAnn = $("btn-clear-ann");
  const btnResetSandbox = $("btn-reset-sandbox");
  const btnToggleActivity = $("btn-toggle-activity");
  const btnToggleSettings = $("btn-toggle-settings");

  const drawer = $("drawer");
  const drawerClose = $("drawer-close");
  const tabActivity = $("tab-activity");
  const tabSettings = $("tab-settings");
  const paneActivity = $("pane-activity");
  const paneSettings = $("pane-settings");
  const timelineList = $("timeline-list");
  const btnClearLog = $("btn-clear-log");

  const commandForm = $("command-form");
  const commandInput = $("command-input");
  const btnMic = $("btn-mic");
  const btnStop = $("btn-stop");

  const settingsForm = $("settings-form");
  const cfgProvider = $("cfg-provider");
  const cfgModel = $("cfg-model");
  const cfgBaseUrl = $("cfg-base-url");
  const cfgApiKey = $("cfg-api-key");
  const apiKeyBadge = $("api-key-badge");
  const cfgMouseSpeed = $("cfg-mouse-speed");
  const valMouseSpeed = $("val-mouse-speed");
  const cfgFps = $("cfg-fps");
  const valFps = $("val-fps");
  const cfgDryRun = $("cfg-dry-run");
  const cfgConfirm = $("cfg-confirm");
  const cfgTakeover = $("cfg-takeover");
  const cfgPrivacy = $("cfg-privacy");
  const cfgTts = $("cfg-tts");
  const cfgAnnotations = $("cfg-annotations");
  const cfgInstructions = $("cfg-instructions");
  const settingsSavedMsg = $("settings-saved-msg");
  const btnTestProvider = $("btn-test-provider");
  const providerTestResult = $("provider-test-result");
  const ollamaRow = $("ollama-row");
  const btnDetectOllama = $("btn-detect-ollama");
  const ollamaStatus = $("ollama-status");
  const ollamaDatalist = $("ollama-models-list");
  const groupModel = $("group-model");
  const groupBaseUrl = $("group-base-url");
  const groupApiKey = $("group-api-key");
  const colorSwatches = $("color-swatches");

  // State
  let ws = null;
  let config = {
    provider: "demo",
    model: "qwen2.5vl:7b",
    base_url: "http://localhost:11434",
    capture_mode: "sandbox",
    annotation_accent_color: "#38bdf8",
    annotation_text_color: "#f8fafc",
    annotation_bg_color: "rgba(15, 23, 42, 0.88)",
    tts_enabled: false,
  };
  let pendingApprovalId = null;
  let captionTimer = null;
  let cursorHideTimer = null;
  let annTimers = new Map();
  let recognition = null;
  let listening = false;
  let lastEscTs = 0;

  const STATE_LABELS = {
    idle: "Ready",
    observing: "Observing",
    thinking: "Thinking",
    acting: "Acting",
    awaiting_approval: "Needs Approval",
    paused_user: "You Took Over",
    stopped: "Stopped",
    error: "Error",
  };

  const PROVIDER_LABELS = {
    demo: "Demo",
    ollama: "Ollama",
    openai_compat: "OpenAI-Compat",
    gemini: "Gemini",
    anthropic: "Claude",
  };

  // ── WebSocket Connection ──────────────────────────────────────────
  function connect() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws`);

    ws.onopen = () => {
      streamOverlayMsg.querySelector("span").textContent = "Waiting for first frame…";
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        handleMessage(msg);
      } catch (err) {
        console.error("WS parse error", err);
      }
    };

    ws.onclose = () => {
      streamOverlayMsg.classList.remove("hidden");
      streamOverlayMsg.querySelector("span").textContent = "Reconnecting to OpenDive…";
      setTimeout(connect, 1500);
    };
  }

  function wsSend(payload) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
    }
  }

  function handleMessage(msg) {
    switch (msg.type) {
      case "init":
        applyConfig(msg.config);
        updateTelemetry(msg.telemetry);
        timelineList.innerHTML = "";
        (msg.timeline || []).forEach(appendTimeline);
        clearAllAnnotations();
        (msg.annotations || []).forEach(renderAnnotation);
        if (!msg.os_capture_available) {
          modeOsBtn.title = "Install mss (pip install mss) for native OS capture";
        }
        break;
      case "frame":
        screenImg.src = `data:image/jpeg;base64,${msg.data}`;
        streamOverlayMsg.classList.add("hidden");
        break;
      case "telemetry":
        updateTelemetry(msg.data);
        break;
      case "config":
        applyConfig(msg.data);
        break;
      case "timeline":
        appendTimeline(msg.data);
        break;
      case "annotation":
        renderAnnotation(msg.data);
        break;
      case "clear_annotations":
        clearAllAnnotations();
        break;
      case "cursor":
        updateCursor(msg.x, msg.y, msg.clicking);
        break;
      case "speak":
        showCaption(msg.text);
        if (msg.tts && config.tts_enabled) speakText(msg.text);
        break;
      case "approval_request":
        showApproval(msg.data);
        break;
      case "approval_resolved":
        hideApproval();
        break;
      case "error":
        showCaption(`Error: ${msg.message}`, 9000);
        break;
      default:
        break;
    }
  }

  // ── Telemetry & Status ────────────────────────────────────────────
  function updateTelemetry(t) {
    if (!t) return;
    statusBadge.className = `status-badge state-${t.state}`;
    statusText.textContent = STATE_LABELS[t.state] || t.state;
    metricFps.textContent = Number(t.fps || 0).toFixed(1);
    metricLatency.textContent = t.last_latency_ms || 0;
    metricProvider.textContent = PROVIDER_LABELS[t.provider] || t.provider;
  }

  // ── Cursor Animation ──────────────────────────────────────────────
  function updateCursor(nx, ny, clicking) {
    aiCursor.classList.remove("hidden");
    aiCursor.style.left = `${(nx * 100).toFixed(2)}%`;
    aiCursor.style.top = `${(ny * 100).toFixed(2)}%`;
    if (clicking) {
      aiCursor.classList.remove("clicking");
      void aiCursor.offsetWidth;
      aiCursor.classList.add("clicking");
    }
    clearTimeout(cursorHideTimer);
    cursorHideTimer = setTimeout(() => aiCursor.classList.add("hidden"), 5000);
  }

  // ── SVG Screen Annotations ────────────────────────────────────────
  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function renderAnnotation(ann) {
    if (!ann || !ann.id) return;
    const existing = document.getElementById(`svg-${ann.id}`);
    if (existing) existing.remove();

    const g = svgEl("g", { id: `svg-${ann.id}`, class: "ann-fade-in" });
    const color = ann.color || config.annotation_accent_color || "#38bdf8";
    const bg = ann.bg_color || config.annotation_bg_color || "rgba(15, 23, 42, 0.9)";
    const textColor = ann.text_color || config.annotation_text_color || "#f8fafc";
    const x = ann.x * STAGE_W;
    const y = ann.y * STAGE_H;

    if (ann.shape === "circle") {
      const r = (ann.radius || 0.045) * STAGE_H;
      // Outer soft glow ring
      g.appendChild(svgEl("circle", {
        cx: x, cy: y, r: r + 5,
        fill: "none", stroke: color, "stroke-width": 2, opacity: 0.28,
      }));
      // Crisp animated main circle
      g.appendChild(svgEl("circle", {
        cx: x, cy: y, r,
        fill: "rgba(56, 189, 248, 0.08)",
        stroke: color, "stroke-width": 3.5,
        "stroke-dasharray": 320, "stroke-dashoffset": 0,
        class: "ann-draw",
      }));
      if (ann.label) {
        drawLabelBadge(g, x, Math.max(26, y - r - 18), ann.label, color, bg, textColor);
      }
    } else if (ann.shape === "rect") {
      const w = (ann.width || 0.14) * STAGE_W;
      const h = (ann.height || 0.07) * STAGE_H;
      g.appendChild(svgEl("rect", {
        x: x - w / 2, y: y - h / 2, width: w, height: h, rx: 10,
        fill: "rgba(56, 189, 248, 0.09)",
        stroke: color, "stroke-width": 3,
      }));
      if (ann.label) {
        drawLabelBadge(g, x, Math.max(26, y - h / 2 - 18), ann.label, color, bg, textColor);
      }
    } else if (ann.shape === "arrow") {
      const x2 = (ann.x2 != null ? ann.x2 : ann.x + 0.08) * STAGE_W;
      const y2 = (ann.y2 != null ? ann.y2 : ann.y + 0.08) * STAGE_H;
      // Stop slightly short of target center so arrowhead frames it cleanly
      const dx = x2 - x;
      const dy = y2 - y;
      const len = Math.hypot(dx, dy) || 1;
      const tx = x2 - (dx / len) * 26;
      const ty = y2 - (dy / len) * 26;
      const line = svgEl("line", {
        x1: x, y1: y, x2: tx, y2: ty,
        stroke: color, "stroke-width": 3.5,
        "stroke-linecap": "round",
        "marker-end": "url(#ann-arrowhead)",
        style: `color:${color}`,
      });
      g.appendChild(line);
      if (ann.label) {
        drawLabelBadge(g, x, Math.max(26, y - 18), ann.label, color, bg, textColor);
      }
    } else if (ann.shape === "text" && ann.label) {
      drawLabelBadge(g, x, y, ann.label, color, bg, textColor, 17);
    }

    annGroup.appendChild(g);
    if (annTimers.has(ann.id)) clearTimeout(annTimers.get(ann.id));
    const timer = setTimeout(() => {
      g.remove();
      annTimers.delete(ann.id);
    }, ann.duration_ms || 8500);
    annTimers.set(ann.id, timer);
  }

  function drawLabelBadge(group, cx, cy, text, accent, bg, textColor, fontSize = 14) {
    const padX = 12;
    const estW = Math.max(66, text.length * (fontSize * 0.56) + padX * 2);
    const h = fontSize + 14;
    const clampedX = Math.max(estW / 2 + 8, Math.min(STAGE_W - estW / 2 - 8, cx));
    const clampedY = Math.max(h / 2 + 8, Math.min(STAGE_H - h / 2 - 8, cy));
    group.appendChild(svgEl("rect", {
      x: clampedX - estW / 2,
      y: clampedY - h / 2,
      width: estW,
      height: h,
      rx: h / 2,
      fill: bg,
      stroke: accent,
      "stroke-width": 1.6,
    }));
    const t = svgEl("text", {
      x: clampedX,
      y: clampedY + fontSize * 0.35,
      "text-anchor": "middle",
      fill: textColor,
      "font-size": fontSize,
      "font-weight": 600,
      "font-family": "Inter, sans-serif",
    });
    t.textContent = text;
    group.appendChild(t);
  }

  function clearAllAnnotations() {
    annTimers.forEach((t) => clearTimeout(t));
    annTimers.clear();
    annGroup.innerHTML = "";
  }

  // ── Caption & TTS ─────────────────────────────────────────────────
  function showCaption(text, durationMs = 7500) {
    captionText.textContent = text;
    captionBar.style.color = config.annotation_text_color || "#f8fafc";
    captionBar.style.background = config.annotation_bg_color || "rgba(15, 23, 42, 0.88)";
    captionBar.classList.remove("hidden");
    clearTimeout(captionTimer);
    captionTimer = setTimeout(() => captionBar.classList.add("hidden"), durationMs);
  }

  function speakText(text) {
    if (!("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.rate = 1.05;
      window.speechSynthesis.speak(u);
    } catch (_) {
      // Ignore TTS errors in headless contexts
    }
  }

  // ── Safety Approval Card ──────────────────────────────────────────
  function showApproval(req) {
    pendingApprovalId = req.id;
    approvalRisk.textContent = `${req.risk_level || "high"} risk · paused for review`;
    approvalDesc.textContent = req.reason || `Approve action: ${req.action?.summary || req.action?.kind}`;
    approvalCard.classList.remove("hidden");
  }

  function hideApproval() {
    pendingApprovalId = null;
    approvalCard.classList.add("hidden");
  }

  btnApproveYes.addEventListener("click", () => {
    if (!pendingApprovalId) return;
    wsSend({ type: "approval", id: pendingApprovalId, approved: true });
    hideApproval();
  });

  btnApproveNo.addEventListener("click", () => {
    if (!pendingApprovalId) return;
    wsSend({ type: "approval", id: pendingApprovalId, approved: false });
    hideApproval();
  });

  // ── Timeline Log ──────────────────────────────────────────────────
  function appendTimeline(entry) {
    if (!entry) return;
    const li = document.createElement("li");
    li.className = `timeline-item role-${entry.role} status-${entry.status || "ok"}`;
    const timeStr = new Date((entry.timestamp || Date.now() / 1000) * 1000).toLocaleTimeString([], {
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
    const lat = entry.latency_ms ? ` · ${entry.latency_ms}ms` : "";
    li.innerHTML = `
      <div class="timeline-meta">
        <span>${escapeHtml(entry.role.toUpperCase())} · ${escapeHtml(entry.kind)}</span>
        <span class="mono">${timeStr}${lat}</span>
      </div>
      <div class="timeline-msg">${escapeHtml(entry.message)}</div>
      ${entry.detail ? `<div class="timeline-detail">${escapeHtml(entry.detail)}</div>` : ""}
    `;
    timelineList.prepend(li);
    while (timelineList.children.length > 80) {
      timelineList.removeChild(timelineList.lastChild);
    }
  }

  function escapeHtml(s) {
    return String(s || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  }

  // ── Drawer & Tabs ─────────────────────────────────────────────────
  function openDrawer(tab) {
    drawer.classList.remove("hidden");
    const isActivity = tab === "activity";
    tabActivity.classList.toggle("active", isActivity);
    tabSettings.classList.toggle("active", !isActivity);
    tabActivity.setAttribute("aria-selected", String(isActivity));
    tabSettings.setAttribute("aria-selected", String(!isActivity));
    paneActivity.classList.toggle("hidden", !isActivity);
    paneSettings.classList.toggle("hidden", isActivity);
    btnToggleActivity.setAttribute("aria-expanded", String(isActivity));
    btnToggleSettings.setAttribute("aria-expanded", String(!isActivity));
  }

  function closeDrawer() {
    drawer.classList.add("hidden");
    btnToggleActivity.setAttribute("aria-expanded", "false");
    btnToggleSettings.setAttribute("aria-expanded", "false");
  }

  btnToggleActivity.addEventListener("click", () => {
    if (!drawer.classList.contains("hidden") && tabActivity.classList.contains("active")) closeDrawer();
    else openDrawer("activity");
  });
  btnToggleSettings.addEventListener("click", () => {
    if (!drawer.classList.contains("hidden") && tabSettings.classList.contains("active")) closeDrawer();
    else openDrawer("settings");
  });
  drawerClose.addEventListener("click", closeDrawer);
  tabActivity.addEventListener("click", () => openDrawer("activity"));
  tabSettings.addEventListener("click", () => openDrawer("settings"));

  btnClearLog.addEventListener("click", async () => {
    await fetch("/api/timeline", { method: "DELETE" });
    timelineList.innerHTML = "";
  });

  // ── Settings Sync ─────────────────────────────────────────────────
  function updateProviderFieldVisibility(provider) {
    const isDemo = provider === "demo";
    const isOllama = provider === "ollama";
    ollamaRow.classList.toggle("hidden", !isOllama);
    groupModel.classList.toggle("hidden", isDemo);
    groupBaseUrl.classList.toggle("hidden", isDemo || provider === "gemini" || provider === "anthropic");
    groupApiKey.classList.toggle("hidden", isDemo || isOllama);
  }

  function applyConfig(cfg) {
    if (!cfg) return;
    config = { ...config, ...cfg };
    cfgProvider.value = cfg.provider || "demo";
    cfgModel.value = cfg.model || "";
    cfgBaseUrl.value = cfg.base_url || "http://localhost:11434";
    cfgApiKey.value = "";
    apiKeyBadge.textContent = cfg.has_api_key ? "(saved)" : "";
    cfgMouseSpeed.value = cfg.mouse_speed ?? 1.0;
    valMouseSpeed.textContent = `${Number(cfgMouseSpeed.value).toFixed(2).replace(/\.00$/, ".0")}×`;
    cfgFps.value = cfg.target_fps ?? 6;
    valFps.textContent = `${cfgFps.value} fps`;
    cfgDryRun.checked = Boolean(cfg.dry_run);
    cfgConfirm.checked = Boolean(cfg.confirm_destructive);
    cfgTakeover.checked = Boolean(cfg.user_always_wins);
    cfgPrivacy.checked = Boolean(cfg.zero_retention);
    cfgTts.checked = Boolean(cfg.tts_enabled);
    cfgAnnotations.checked = Boolean(cfg.annotations_enabled);
    cfgInstructions.value = cfg.custom_instructions || "";

    modeSandboxBtn.classList.toggle("active", cfg.capture_mode !== "os");
    modeOsBtn.classList.toggle("active", cfg.capture_mode === "os");

    colorSwatches.querySelectorAll(".swatch").forEach((sw) => {
      sw.classList.toggle("active", sw.dataset.color === cfg.annotation_accent_color);
    });
    updateProviderFieldVisibility(cfg.provider);
  }

  cfgProvider.addEventListener("change", () => {
    const p = cfgProvider.value;
    updateProviderFieldVisibility(p);
    if (p === "ollama") {
      cfgBaseUrl.value = "http://localhost:11434";
      cfgModel.value = cfgModel.value || "qwen2.5vl:7b";
    } else if (p === "openai_compat") {
      cfgBaseUrl.value = "https://openrouter.ai/api/v1";
      cfgModel.value = "google/gemini-2.5-flash";
    } else if (p === "gemini") {
      cfgModel.value = "gemini-2.5-flash";
    } else if (p === "anthropic") {
      cfgModel.value = "claude-sonnet-4-20250514";
    }
  });

  cfgMouseSpeed.addEventListener("input", () => {
    valMouseSpeed.textContent = `${Number(cfgMouseSpeed.value).toFixed(2).replace(/\.00$/, ".0")}×`;
  });
  cfgFps.addEventListener("input", () => {
    valFps.textContent = `${cfgFps.value} fps`;
  });

  colorSwatches.querySelectorAll(".swatch").forEach((sw) => {
    sw.addEventListener("click", () => {
      colorSwatches.querySelectorAll(".swatch").forEach((s) => s.classList.remove("active"));
      sw.classList.add("active");
      config.annotation_accent_color = sw.dataset.color;
    });
  });

  btnDetectOllama.addEventListener("click", async () => {
    ollamaStatus.textContent = "Checking…";
    try {
      const resp = await fetch(`/api/providers/ollama?base_url=${encodeURIComponent(cfgBaseUrl.value)}`);
      const data = await resp.json();
      ollamaDatalist.innerHTML = "";
      if (data.reachable && data.models.length) {
        data.models.forEach((m) => {
          const opt = document.createElement("option");
          opt.value = m;
          ollamaDatalist.appendChild(opt);
        });
        cfgModel.setAttribute("list", "ollama-models-list");
        cfgModel.value = data.models[0];
        ollamaStatus.textContent = `Found ${data.models.length} model(s)`;
      } else {
        ollamaStatus.textContent = "Ollama not running locally";
      }
    } catch (_) {
      ollamaStatus.textContent = "Could not reach Ollama";
    }
  });

  settingsForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const patch = {
      provider: cfgProvider.value,
      model: cfgModel.value.trim(),
      base_url: cfgBaseUrl.value.trim(),
      mouse_speed: Number(cfgMouseSpeed.value),
      target_fps: Number(cfgFps.value),
      dry_run: cfgDryRun.checked,
      confirm_destructive: cfgConfirm.checked,
      user_always_wins: cfgTakeover.checked,
      zero_retention: cfgPrivacy.checked,
      tts_enabled: cfgTts.checked,
      annotations_enabled: cfgAnnotations.checked,
      annotation_accent_color: config.annotation_accent_color,
      custom_instructions: cfgInstructions.value.trim(),
    };
    if (cfgApiKey.value.trim()) patch.api_key = cfgApiKey.value.trim();
    const resp = await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const data = await resp.json();
    applyConfig(data.config);
    settingsSavedMsg.textContent = "Saved ✓";
    setTimeout(() => { settingsSavedMsg.textContent = ""; }, 2500);
  });

  if (btnTestProvider) {
    btnTestProvider.addEventListener("click", async () => {
      providerTestResult.textContent = "Testing connection…";
      providerTestResult.style.color = "#94a3b8";
      try {
        const resp = await fetch("/api/providers/test", { method: "POST" });
        const data = await resp.json();
        providerTestResult.textContent = data.ok ? `✓ ${data.message}` : `✕ ${data.message}`;
        providerTestResult.style.color = data.ok ? "#34d399" : "#f87171";
      } catch (err) {
        providerTestResult.textContent = `✕ Failed: ${err}`;
        providerTestResult.style.color = "#f87171";
      }
    });
  }

  // ── Top Bar Controls ──────────────────────────────────────────────
  async function setCaptureMode(mode) {
    const resp = await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capture_mode: mode }),
    });
    const data = await resp.json();
    applyConfig(data.config);
  }
  modeSandboxBtn.addEventListener("click", () => setCaptureMode("sandbox"));
  modeOsBtn.addEventListener("click", () => setCaptureMode("os"));
  btnClearAnn.addEventListener("click", () => wsSend({ type: "clear_annotations" }));
  btnResetSandbox.addEventListener("click", async () => {
    await fetch("/api/sandbox/event", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "reset" }),
    });
    showCaption("Sandbox desktop reset.", 2600);
  });
  captionClose.addEventListener("click", () => captionBar.classList.add("hidden"));

  // ── Direct User Takeover on Screen Stage ──────────────────────────
  screenStage.addEventListener("click", (ev) => {
    if (ev.target.closest(".approval-card") || ev.target.closest(".caption-bar")) return;
    const rect = screenStage.getBoundingClientRect();
    const nx = (ev.clientX - rect.left) / rect.width;
    const ny = (ev.clientY - rect.top) / rect.height;
    if (config.capture_mode === "sandbox") {
      wsSend({ type: "sandbox_click", x: nx, y: ny });
    } else {
      wsSend({ type: "user_takeover", event: "click" });
    }
  });

  // ── Command Dock & Quick Prompts ──────────────────────────────────
  function submitGoal(text, source = "text") {
    const trimmed = (text || "").trim();
    if (!trimmed) return;
    wsSend({ type: "goal", text: trimmed, source });
    commandInput.value = "";
  }

  commandForm.addEventListener("submit", (e) => {
    e.preventDefault();
    submitGoal(commandInput.value, "text");
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => submitGoal(chip.dataset.prompt, "chip"));
  });

  btnStop.addEventListener("click", () => wsSend({ type: "stop", reason: "Stop button clicked" }));

  // Double-Esc emergency kill switch (matches Skydive UX)
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const now = performance.now();
      wsSend({ type: "esc_tap" });
      if (now - lastEscTs <= 1000) {
        wsSend({ type: "stop", reason: "Double-Esc kill switch" });
        lastEscTs = 0;
      } else {
        lastEscTs = now;
      }
    }
  });

  // ── Voice Input (Web Speech API — Free, Zero Install) ─────────────
  function toggleVoice() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      showCaption("Voice recognition isn't available in this browser. Type your command or install faster-whisper locally.", 5500);
      return;
    }
    if (listening && recognition) {
      recognition.stop();
      return;
    }
    recognition = new SpeechRecognition();
    recognition.lang = "en-US";
    recognition.continuous = true;
    recognition.interimResults = true;

    recognition.onstart = () => {
      listening = true;
      btnMic.classList.add("listening");
      btnMic.setAttribute("aria-pressed", "true");
      commandInput.placeholder = "Listening… speak naturally to command or steer";
    };
    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          submitGoal(chunk, "voice");
        } else {
          interim += chunk;
        }
      }
      if (interim) commandInput.value = interim;
    };
    recognition.onerror = () => {
      stopVoiceUI();
    };
    recognition.onend = () => {
      stopVoiceUI();
    };
    recognition.start();
  }

  function stopVoiceUI() {
    listening = false;
    btnMic.classList.remove("listening");
    btnMic.setAttribute("aria-pressed", "false");
    commandInput.placeholder = "Ask OpenDive by voice or text — or steer mid-task…";
  }

  btnMic.addEventListener("click", toggleVoice);

  // Start!
  connect();
})();
