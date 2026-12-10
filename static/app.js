/* Mission Control v3 — Hyper-Nerdy Dev Telemetry & Multi-Agent Cockpit */
(() => {
  "use strict";

  const XTERM_THEME = {
    background: "#07080b", foreground: "#dce3f0", cursor: "#e0af68", cursorAccent: "#07080b",
    selectionBackground: "#283457", black: "#181a28", red: "#f7768e", green: "#9ece6a",
    yellow: "#e0af68", blue: "#7aa2f7", magenta: "#bb9af7", cyan: "#56d4ff", white: "#c0caf5",
    brightBlack: "#4e566b", brightRed: "#ff8da1", brightGreen: "#b5e890", brightYellow: "#f2c683",
    brightBlue: "#9bbbff", brightMagenta: "#d2b6ff", brightCyan: "#8ae3ff", brightWhite: "#f0f4ff",
  };

  const state = {
    sessions: [],
    activeSessionId: null,
    activeAgent: "agy",
    splitMode: false,
    followAI: true,
    povMode: "code", // code | diff | git | stats | tokens | mcp | harness | persyst
    mapMode: "files", // files | arch | architectures | log
    expMode: "files", // files | search
    arch2Subtab: "flow", // flow | modules | routes
    selectedFile: null,
    openTabs: [],
    highlightLine: null,
    lastFileMtime: 0,
    lastFreshEditAt: 0,
    openDirs: new Set(),
    treeData: null,
    flatFiles: [],
    graphData: { nodes: [], edges: [], arch: [], total_files: 0 },
    architecturesData: null,
    fileCache: null,
    gitData: null,
    gitStatuses: {},
    statsData: null,
    tokensData: null,
    mcpData: null,
    harnessData: null,
    persystData: null,
    persystRoi: null,
    persystLoading: false,
    persystError: "",
    persystSort: "recent",
    persystSearchQuery: "",
    persystSearchMode: "rrf",
    persystSearchResults: null,
    persystContextPack: null,
    persystConsolidation: null,
    fileMemHistory: null,
    uiState: {},
    uiStateLoaded: false,
    customAgents: [],
    agentPresets: [],
    macros: [],
    notificationsEnabled: true,
    notifications: [],
    unreadNotifs: 0,
    notifDrawerOpen: false,
    lastNotifSeq: -1,
    mcpFilter: "all",
    mcpShowAdd: false,
    mcpExpandedTools: new Set(),
    mcpTestResults: {},
    mcpForm: { name: "", target: "both", transport: "stdio", command: "", args: "", url: "", env: "", error: "" },
    harnessLoopCmd: "",
    tasks: [],
    events: [],
    commitPreview: null,
    gitMsgDraft: "",
  };

  // ── AUTH TOKEN + HELPERS ───────────────────────────────────────────────
  const MC_TOKEN = document.querySelector('meta[name="mc-token"]')?.getAttribute("content") || "";
  function authHeaders(extra = {}) {
    const h = { ...extra };
    if (MC_TOKEN) h["X-MC-Token"] = MC_TOKEN;
    return h;
  }
  async function apiGet(url) {
    const r = await fetch(url, { headers: authHeaders() });
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return r.json();
  }
  async function apiPost(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body || {}),
    });
    return r.json();
  }
  async function apiDelete(url) {
    const r = await fetch(url, { method: "DELETE", headers: authHeaders() });
    return r;
  }

  const SVG_BELL_ON = '<svg class="ui-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 6.5a3.5 3.5 0 0 1 7 0c0 3 1.5 4 1.5 4H3s1.5-1 1.5-4"/><path d="M6.7 13a1.5 1.5 0 0 0 2.6 0"/></svg>';
  const SVG_BELL_OFF = '<svg class="ui-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5.2 4.6a3.5 3.5 0 0 1 6.3 1.9c0 1.4.3 2.4.7 3"/><path d="M4.5 7.5c-.2 2.1-1.5 3-1.5 3h7.5"/><path d="M6.7 13a1.5 1.5 0 0 0 2.6 0"/><line x1="2.2" y1="2.2" x2="13.8" y2="13.8"/></svg>';
  const SVG_AGENT = {
    agy: '<svg class="agent-ico agy" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2.2 13 13.5H10.4L8 7.8 5.6 13.5H3L8 2.2Z"/><path d="M5.2 10.6h5.6" stroke-opacity="0.7"/></svg>',
    opencode: '<svg class="agent-ico opencode" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2 13.2 5v6L8 14 2.8 11V5L8 2Z"/><path d="M6.2 6.5 4.7 8l1.5 1.5M9.8 6.5 11.3 8 9.8 9.5"/></svg>',
    shell: '<svg class="agent-ico shell" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 5 7 8 3.5 11"/><line x1="8.5" y1="11" x2="12.5" y2="11"/></svg>',
  };

  function updateBellIcon() {
    const nb = document.getElementById("btn-toggle-notify");
    if (!nb) return;
    nb.classList.toggle("active", state.notificationsEnabled);
    nb.classList.toggle("muted", !state.notificationsEnabled);
    const badge = document.getElementById("notif-badge");
    const svg = nb.querySelector("svg");
    if (svg) svg.outerHTML = state.notificationsEnabled ? SVG_BELL_ON : SVG_BELL_OFF;
    if (badge) {
      badge.textContent = state.unreadNotifs > 99 ? "99+" : String(state.unreadNotifs);
      badge.classList.toggle("hidden", state.unreadNotifs <= 0);
    }
    const muteBtn = document.getElementById("btn-notif-mute");
    if (muteBtn) muteBtn.textContent = state.notificationsEnabled ? "Sound ON" : "Muted";
  }

  function renderNotifDrawer() {
    const list = document.getElementById("notif-list");
    if (!list) return;
    if (!state.notifications.length) {
      list.innerHTML = `<div class="notif-empty">No notifications yet.</div>`;
      return;
    }
    list.innerHTML = state.notifications.slice(0, 25).map((n) => `
      <div class="notif-item" data-notif-sid="${escHtml(n.session_id || "")}" data-notif-kind="${escHtml(n.kind || "")}" data-notif-path="${escHtml(n.path || "")}">
        <div class="notif-item-top">
          <span class="notif-title">${escHtml(n.title || "Notification")}</span>
          <span class="notif-ts">${escHtml(n.ts || "")}</span>
        </div>
        <div class="notif-body">${escHtml(n.body || "")}</div>
      </div>`).join("");
  }

  function handleIncomingNotification(rec, triggerAlert = true) {
    if (!rec || !rec.seq) return;
    if (state.lastNotifSeq >= rec.seq) return;
    state.lastNotifSeq = rec.seq;
    if (!state.notifications.some((x) => x.seq === rec.seq)) {
      state.notifications.unshift(rec);
      if (state.notifications.length > 40) state.notifications = state.notifications.slice(0, 40);
    }
    if (!state.notifDrawerOpen) state.unreadNotifs += 1;
    updateBellIcon();
    renderNotifDrawer();
    if (triggerAlert && state.notificationsEnabled) {
      playChime();
      toast(`${rec.title}: ${rec.body}`, "ok");
    }
  }

  function parseDiffWrittenLines(diffText) {
    const added = new Set();
    const modified = new Set();
    const deleted = new Set();
    const written = new Set();
    let lastWritten = null;
    if (!diffText) return { added, modified, deleted, written, lastWritten };
    let newLine = 0;
    let pendingDels = 0;
    for (const raw of diffText.split("\n")) {
      const hm = raw.match(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
      if (hm) {
        if (pendingDels > 0 && newLine > 0) deleted.add(Math.max(1, newLine - 1));
        pendingDels = 0;
        newLine = Number(hm[1]);
        continue;
      }
      if (newLine === 0) continue;
      if (raw.startsWith("-") && !raw.startsWith("---")) {
        pendingDels++;
      } else if (raw.startsWith("+") && !raw.startsWith("+++")) {
        if (pendingDels > 0) {
          modified.add(newLine);
          pendingDels--;
        } else {
          added.add(newLine);
        }
        written.add(newLine);
        lastWritten = newLine;
        newLine++;
      } else {
        if (pendingDels > 0) {
          deleted.add(Math.max(1, newLine - 1));
          pendingDels = 0;
        }
        newLine++;
      }
    }
    if (pendingDels > 0 && newLine > 0) deleted.add(Math.max(1, newLine - 1));
    return { added, modified, deleted, written, lastWritten };
  }

  function renderBreadcrumb(relPath) {
    const el = document.getElementById("pov-path");
    if (!el) return;
    if (!relPath) { el.textContent = "—"; return; }
    const parts = relPath.split("/").filter(Boolean);
    el.innerHTML = parts.map((p, idx) =>
      `<span class="bc-seg ${idx === parts.length - 1 ? "last" : ""}">${escHtml(p)}</span>`
    ).join('<span class="bc-sep">›</span>');
  }

  function renderPovTabs() {
    const bar = document.getElementById("pov-tabs");
    if (!bar) return;
    const show = (state.povMode === "code" || state.povMode === "diff") && state.openTabs.length > 0;
    bar.classList.toggle("hidden", !show);
    if (!show) return;
    bar.innerHTML = state.openTabs.map((p) => {
      const name = p.split("/").pop();
      const active = p === state.selectedFile;
      const st = state.gitStatuses[p] || (state.fileCache && state.fileCache.path === p ? state.fileCache.status : "");
      const dotCls = st === "??" || st === "A" ? "new" : (st === "D" ? "del" : (st ? "mod" : ""));
      return `
        <div class="pov-tab ${active ? "active" : ""}" data-pov-tab="${escHtml(p)}" title="${escHtml(p)}${st ? ` [${st}]` : ""}">
          ${fileIcon(name)}
          <span>${escHtml(name)}</span>
          ${dotCls ? `<span class="pov-tab-dot ${dotCls}"></span>` : ""}
          <span class="pov-tab-x" data-pov-tab-close="${escHtml(p)}" title="Close tab">×</span>
        </div>`;
    }).join("");
  }

  function playChime() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      const ctx = new AC();
      const now = ctx.currentTime;
      [660, 880].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.11);
        gain.gain.setValueAtTime(0.001, now + idx * 0.11);
        gain.gain.exponentialRampToValueAtTime(0.06, now + idx * 0.11 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0008, now + idx * 0.11 + 0.22);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.11);
        osc.stop(now + idx * 0.11 + 0.24);
      });
      setTimeout(() => { try { ctx.close(); } catch (_) {} }, 500);
    } catch (_) {}
  }

  let uiSaveTimer = null;

  function activeSessionObj() {
    return state.sessions.find((x) => x.id === state.activeSessionId) || null;
  }

  function snapshotWorkspaceState(wsPath) {
    if (!wsPath) return null;
    const viewer = document.getElementById("pov-viewer");
    return {
      openTabs: state.openTabs.slice(0, 6),
      selectedFile: state.selectedFile || "",
      openDirs: Array.from(state.openDirs).slice(0, 80),
      povScrollTop: viewer && (state.povMode === "code" || state.povMode === "diff") ? Math.round(viewer.scrollTop || 0) : 0,
    };
  }

  function buildUiStatePatch() {
    const sb = document.getElementById("sidebar");
    const ex = document.getElementById("explorer-pane");
    const rc = document.getElementById("right-col");
    const pv = document.getElementById("aipov-pane");
    const cur = activeSessionObj();
    const patch = {
      sbW: sb?.style.width || "",
      exW: ex?.style.width || "",
      rcW: rc?.style.width || "",
      pvH: pv?.style.height || "",
      exHidden: ex ? ex.classList.contains("hidden") : false,
      rcHidden: rc ? rc.classList.contains("hidden") : false,
      activeAgent: state.activeAgent,
      splitMode: state.splitMode,
      followAI: state.followAI,
      povMode: state.povMode,
      mapMode: state.mapMode,
      expMode: state.expMode,
      arch2Subtab: state.arch2Subtab,
      fontSize: typeof uiFontSize === "number" ? uiFontSize : 13,
      mcpFilter: state.mcpFilter,
      persystSort: state.persystSort,
    };
    if (cur?.path) {
      patch.active_path = cur.path;
      const wsSnap = snapshotWorkspaceState(cur.path);
      patch.workspaces = { [cur.path]: wsSnap };
      if (!state.uiState.workspaces || typeof state.uiState.workspaces !== "object") {
        state.uiState.workspaces = {};
      }
      state.uiState.workspaces[cur.path] = wsSnap;
    }
    Object.assign(state.uiState, { ...patch, workspaces: state.uiState.workspaces || {} });
    return patch;
  }

  function saveUiState(immediate = false) {
    if (!state.uiStateLoaded) return;
    const patch = buildUiStatePatch();
    try { localStorage.setItem("mc_layout", JSON.stringify(patch)); } catch (_) {}
    const flush = () => {
      try {
        fetch("/api/ui-state", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify(patch),
          keepalive: immediate,
        }).catch(() => {});
      } catch (_) {}
    };
    clearTimeout(uiSaveTimer);
    if (immediate) flush();
    else uiSaveTimer = setTimeout(flush, 260);
  }

  function saveLayout() {
    saveUiState(false);
  }

  function applyGlobalUiState(cfg) {
    if (!cfg || typeof cfg !== "object") return;
    const sb = document.getElementById("sidebar");
    const ex = document.getElementById("explorer-pane");
    const rc = document.getElementById("right-col");
    const pv = document.getElementById("aipov-pane");
    if (cfg.sbW && sb) sb.style.width = cfg.sbW;
    if (cfg.exW && ex) ex.style.width = cfg.exW;
    if (cfg.rcW && rc) rc.style.width = cfg.rcW;
    if (cfg.pvH && pv) {
      pv.style.flex = "none";
      pv.style.height = cfg.pvH;
    }
    if (typeof cfg.exHidden === "boolean" && ex) {
      ex.classList.toggle("hidden", cfg.exHidden);
      document.getElementById("btn-toggle-explorer")?.classList.toggle("active", !cfg.exHidden);
    }
    if (typeof cfg.rcHidden === "boolean" && rc) {
      rc.classList.toggle("hidden", cfg.rcHidden);
      document.getElementById("btn-toggle-right")?.classList.toggle("active", !cfg.rcHidden);
    }
    if (typeof cfg.activeAgent === "string" && cfg.activeAgent) state.activeAgent = cfg.activeAgent;
    if (typeof cfg.splitMode === "boolean") {
      state.splitMode = cfg.splitMode;
      document.getElementById("btn-toggle-split")?.classList.toggle("active", cfg.splitMode);
    }
    if (typeof cfg.followAI === "boolean") {
      state.followAI = cfg.followAI;
      document.getElementById("btn-follow-ai")?.classList.toggle("active", cfg.followAI);
    }
    if (["code", "diff", "git", "stats", "tokens", "mcp", "harness", "persyst"].includes(cfg.povMode)) {
      state.povMode = cfg.povMode;
    }
    if (["files", "arch", "architectures", "log"].includes(cfg.mapMode)) {
      state.mapMode = cfg.mapMode;
    }
    if (["files", "search"].includes(cfg.expMode)) {
      state.expMode = cfg.expMode;
    }
    if (["flow", "modules", "routes"].includes(cfg.arch2Subtab)) {
      state.arch2Subtab = cfg.arch2Subtab;
    }
    if (["all", "agy", "opencode", "project"].includes(cfg.mcpFilter)) {
      state.mcpFilter = cfg.mcpFilter;
    }
    if (["recent", "important"].includes(cfg.persystSort)) {
      state.persystSort = cfg.persystSort;
    }
    if (typeof cfg.fontSize === "number" && cfg.fontSize >= 10 && cfg.fontSize <= 18) {
      applyFontSize(cfg.fontSize, false);
    }
  }

  function restoreWorkspaceState(wsPath) {
    const ws = wsPath && state.uiState?.workspaces ? state.uiState.workspaces[wsPath] : null;
    if (!ws || typeof ws !== "object") return false;
    state.openTabs = Array.isArray(ws.openTabs) ? ws.openTabs.filter((x) => typeof x === "string").slice(0, 6) : [];
    state.openDirs = new Set(Array.isArray(ws.openDirs) ? ws.openDirs.filter((x) => typeof x === "string") : []);
    state.selectedFile = typeof ws.selectedFile === "string" && ws.selectedFile ? ws.selectedFile : (state.openTabs[0] || null);
    return Boolean(state.selectedFile || state.openTabs.length || state.openDirs.size);
  }

  async function loadUiState() {
    let cfg = {};
    try {
      const data = await apiGet("/api/ui-state");
      if (data && typeof data.ui_state === "object" && data.ui_state) {
        cfg = { ...data.ui_state };
        if (!cfg.active_path && data.active_path) cfg.active_path = data.active_path;
      }
    } catch (_) {}
    if (!Object.keys(cfg).length) {
      try {
        const raw = localStorage.getItem("mc_layout");
        if (raw) cfg = JSON.parse(raw) || {};
      } catch (_) {}
    }
    state.uiState = cfg;
    applyGlobalUiState(cfg);
    return cfg;
  }

  function restoreLayout() {
    try {
      const raw = localStorage.getItem("mc_layout");
      if (raw) applyGlobalUiState(JSON.parse(raw));
    } catch (_) {}
  }

  window.addEventListener("pagehide", () => saveUiState(true));
  window.addEventListener("beforeunload", () => saveUiState(true));
  let toastTimer = null;
  function toast(msg, kind = "error") {
    if (!msg) return;
    let el = document.getElementById("mc-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "mc-toast";
      document.body.appendChild(el);
    }
    el.textContent = String(msg);
    el.className = `mc-toast show ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 4200);
  }
  async function apiAction(url, body, failMsg) {
    try {
      const res = await apiPost(url, body);
      if (res && res.error) toast(res.error);
      else if (res && res.ok === false && res.error) toast(res.error);
      return res || { ok: false };
    } catch (e) {
      toast(failMsg || `Request failed: ${e.message || e}`);
      return { ok: false, error: String(e) };
    }
  }
  function escHtml(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function fmtAgo(ts) {
    if (!ts) return "";
    const d = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (d < 5) return "now";
    if (d < 60) return `${d}s ago`;
    if (d < 3600) return `${Math.floor(d / 60)}m ago`;
    if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
    return `${Math.floor(d / 86400)}d ago`;
  }
  function fmtRate(bps) {
    if (bps < 1024) return `${Math.round(bps)}B`;
    if (bps < 1048576) return `${(bps / 1024).toFixed(0)}K`;
    return `${(bps / 1048576).toFixed(1)}M`;
  }
  function fmtTokens(n) {
    const v = Number(n || 0);
    if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
    if (v >= 10_000) return `${(v / 1000).toFixed(1)}K`;
    if (v >= 1000) return `${(v / 1000).toFixed(2)}K`;
    return String(Math.round(v));
  }
  function flattenFiles(nodes, acc = []) {
    for (const n of nodes || []) {
      if (n.type === "file") acc.push(n.path);
      else if (n.children) flattenFiles(n.children, acc);
    }
    return acc;
  }

  // ── TOP TELEMETRY HUD ──────────────────────────────────────────────────
  function updateClock() {
    const d = new Date();
    document.getElementById("hud-clock").textContent = d.toTimeString().slice(0, 8);
  }

  async function refreshTelemetry() {
    try {
      const t = await apiGet("/api/telemetry");
      const cpuEl = document.getElementById("hud-cpu");
      cpuEl.textContent = `${t.cpu.toFixed(0)}%`;
      cpuEl.className = `hm-val ${t.cpu > 85 ? "hot" : t.cpu > 60 ? "warn" : ""}`;

      // Sparkline
      const hist = t.cpu_history || [];
      if (hist.length > 1) {
        const pts = hist.map((v, i) => {
          const x = (i / (hist.length - 1)) * 64;
          const y = 15 - (Math.min(100, Math.max(0, v)) / 100) * 14;
          return `${x.toFixed(1)},${y.toFixed(1)}`;
        }).join(" ");
        document.getElementById("hud-spark-line").setAttribute("points", pts);
      }

      // Per-core micro-bars
      const coresEl = document.getElementById("hud-cores");
      const cores = t.cores || [];
      if (coresEl.childElementCount !== cores.length) {
        coresEl.innerHTML = cores.map(() => '<span class="core-bar"></span>').join("");
      }
      cores.forEach((v, idx) => {
        const b = coresEl.children[idx];
        if (!b) return;
        const h = Math.max(2, Math.round((v / 100) * 13));
        b.style.height = `${h}px`;
        b.style.background = v > 85 ? "#f7768e" : v > 55 ? "#e0af68" : "#56d4ff";
      });

      // RAM + zram
      const m = t.mem;
      const memEl = document.getElementById("hud-mem");
      memEl.textContent = `${m.used_gb.toFixed(1)}/${m.total_gb.toFixed(1)}G`;
      memEl.className = `hm-val ${m.pct > 86 ? "hot" : m.pct > 72 ? "warn" : ""}`;
      document.getElementById("hud-mem-fill").style.width = `${Math.min(100, m.pct)}%`;
      document.getElementById("hud-swap").textContent = m.swap_total_gb > 0 ? `z:${m.swap_pct.toFixed(0)}%` : "";

      // Temp
      const tmpEl = document.getElementById("hud-temp");
      if (t.temp != null) {
        tmpEl.textContent = `${Math.round(t.temp)}°C`;
        tmpEl.className = `hm-val ${t.temp >= 84 ? "hot" : t.temp >= 72 ? "warn" : "ok"}`;
      } else {
        tmpEl.textContent = "—";
      }

      // Net
      document.getElementById("hud-net").textContent = `↓${fmtRate(t.net_rx)} ↑${fmtRate(t.net_tx)}`;

      // Battery
      const batEl = document.getElementById("hud-bat");
      if (t.battery) {
        const chg = t.battery.status === "Charging" ? "⚡" : "";
        const w = t.battery.watts != null ? `·${t.battery.watts}W` : "";
        batEl.textContent = `${chg}${t.battery.pct}%${w}`;
        batEl.className = `hm-val ${t.battery.pct <= 20 && !chg ? "hot" : chg ? "ok" : ""}`;
      }

      document.getElementById("hud-load").textContent = t.load;
      if (typeof t.notifications_enabled === "boolean") {
        state.notificationsEnabled = t.notifications_enabled;
        updateBellIcon();
      }
      if (t.last_notification && t.last_notification.seq) {
        if (state.lastNotifSeq === -1) {
          state.lastNotifSeq = t.last_notification.seq;
        } else {
          handleIncomingNotification(t.last_notification, true);
        }
      } else if (state.lastNotifSeq === -1) {
        state.lastNotifSeq = 0;
      }
      if (typeof updateStatusFooter === "function") updateStatusFooter(t);
    } catch (_) {}
  }

  // ── XTERM PTY SLOTS ────────────────────────────────────────────────────
  class TermSlot {
    constructor(hostEl, defaultAgent = null) {
      this.hostEl = hostEl;
      this.term = new window.Terminal({
        fontFamily: '"JetBrainsMono Nerd Font", "JetBrains Mono", monospace',
        fontSize: 13,
        lineHeight: defaultAgent === "opencode" ? 1.02 : 1.12,
        cursorBlink: true,
        cursorStyle: "bar",
        scrollback: 2500,
        customGlyphs: true,
        rescaleOverlappingGlyphs: true,
        scrollOnUserInput: true,
        theme: XTERM_THEME,
      });
      this.fitAddon = new window.FitAddon.FitAddon();
      this.term.loadAddon(this.fitAddon);
      if (window.WebLinksAddon?.WebLinksAddon) {
        this.term.loadAddon(new window.WebLinksAddon.WebLinksAddon((_event, uri) => {
          if (/^https?:\/\//i.test(uri)) apiAction("/api/open-url", { url: uri }, "Could not open link");
        }));
      }
      this.term.open(hostEl);
      this.ws = null;
      this.key = null;
      this.agent = defaultAgent;
      this.lastCols = 0;
      this.lastRows = 0;
      this.wheelAccum = 0;

      this.term.onData((data) => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(data);
      });

      // When OpenCode enables SGR mouse tracking (?1000h/?1006h), let xterm.js
      // forward genuine coordinate-aware mouse wheel events directly so smooth
      // scrolling works in chat, sidebars, and modals. Only fall back to
      // PageUp/PageDown if mouse tracking is inactive in the alternate screen.
      this.term.attachCustomWheelEventHandler((ev) => {
        if (this.agent !== "opencode") return true;
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return true;
        if (this.term.buffer.active.type !== "alternate") return true;
        if (this.term.modes && this.term.modes.mouseTrackingMode !== "none") return true;
        if (!ev.deltaY) return true;
        if ((ev.deltaY < 0 && this.wheelAccum > 0) || (ev.deltaY > 0 && this.wheelAccum < 0)) {
          this.wheelAccum = 0;
        }
        this.wheelAccum += ev.deltaY;
        const dir = this.wheelAccum < 0 ? -1 : 1;
        const pages = Math.floor(Math.abs(this.wheelAccum) / 60);
        if (pages > 0) {
          this.wheelAccum -= dir * pages * 60;
          const seq = dir < 0 ? "\x1b[5~" : "\x1b[6~"; // PageUp / PageDown
          for (let i = 0; i < Math.min(pages, 5); i++) this.ws.send(seq);
        }
        ev.preventDefault();
        return false;
      });

      this.term.attachCustomKeyEventHandler((ev) => {
        if (ev.type === "keydown" && ev.ctrlKey && ev.shiftKey && ev.code === "KeyC") {
          const sel = this.term.getSelection();
          if (sel && navigator.clipboard) navigator.clipboard.writeText(sel).catch(() => {});
          return false;
        }
        if (ev.type === "keydown" && ev.ctrlKey && ev.shiftKey && ev.code === "KeyV") {
          if (navigator.clipboard) {
            navigator.clipboard.readText().then((t) => {
              if (t && this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(t);
            }).catch(() => {});
          }
          return false;
        }
        // Let global shortcuts bubble out of xterm
        if (ev.type === "keydown" && ((ev.ctrlKey && (ev.code === "KeyK" || ev.code === "KeyP")) || (ev.ctrlKey && ev.shiftKey && ev.code === "KeyF"))) {
          return false;
        }
        if (ev.type === "keydown" && ev.altKey && (/^Digit[1-9]$/.test(ev.code) || ev.code === "KeyS")) {
          return false;
        }
        return true;
      });
    }

    connect(sessionId, agent) {
      const nextKey = `${sessionId}:${agent}`;
      if (this.key === nextKey && this.ws &&
          (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
        if (this.ws.readyState === WebSocket.OPEN) this.fit();
        return;
      }
      this.disconnect();
      this.key = nextKey;
      this.agent = agent;
      this.lastCols = 0;
      this.lastRows = 0;
      this.term.reset();
      if (this.hostEl.offsetWidth >= 40 && this.hostEl.offsetHeight >= 40) {
        try { this.fitAddon.fit(); } catch (_) {}
      }
      const initCols = this.term.cols || 100;
      const initRows = this.term.rows || 30;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const qs = new URLSearchParams();
      if (MC_TOKEN) qs.set("token", MC_TOKEN);
      qs.set("cols", String(initCols));
      qs.set("rows", String(initRows));
      const ws = new WebSocket(`${proto}://${location.host}/ws/pty/${sessionId}/${agent}?${qs.toString()}`);
      this.ws = ws;
      ws.onopen = () => {
        this.lastCols = initCols;
        this.lastRows = initRows;
        this.fit();
      };
      ws.onmessage = (ev) => { if (typeof ev.data === "string") this.term.write(ev.data); };
      ws.onclose = () => { if (this.ws === ws) this.ws = null; };
    }

    restart() {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        if (!this.hostEl.classList.contains("term-inactive") && this.hostEl.offsetWidth >= 40 && this.hostEl.offsetHeight >= 40) {
          try { this.fitAddon.fit(); } catch (_) {}
        }
        const cols = this.term.cols || 100;
        const rows = this.term.rows || 30;
        this.term.reset();
        this.lastCols = cols;
        this.lastRows = rows;
        this.ws.send("\x00" + JSON.stringify({ type: "restart", cols, rows }));
        setTimeout(() => this.fit(), 180);
      } else if (this.key || (state.activeSessionId && this.agent)) {
        const [sid, ag] = this.key ? this.key.split(":") : [state.activeSessionId, this.agent];
        this.key = null;
        this.connect(sid, ag);
      }
    }

    redraw() {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
      this.fit();
      try { this.term.refresh(0, this.term.rows - 1); } catch (_) {}
      this.ws.send("\x00" + JSON.stringify({ type: "redraw" }));
    }

    disconnect() {
      if (this.ws) { try { this.ws.close(); } catch (_) {} this.ws = null; }
      this.key = null;
    }

    fit() {
      if (this.hostEl.classList.contains("term-inactive") || this.hostEl.classList.contains("hidden")) return;
      if (this.hostEl.offsetWidth < 40 || this.hostEl.offsetHeight < 40) return;
      try { this.fitAddon.fit(); this.sendResize(); } catch (_) {}
    }

    sendResize(force = false) {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
      const cols = this.term.cols;
      const rows = this.term.rows;
      if (!force && cols === this.lastCols && rows === this.lastRows) return;
      this.lastCols = cols;
      this.lastRows = rows;
      this.ws.send("\x00" + JSON.stringify({ type: "resize", cols, rows }));
    }
  }

  // Lazy long-lived terminal per agent: only allocates xterm.js when an agent
  // tab is actually opened, while keeping it alive across tab switches so
  // OpenCode's alternate screen never resets.
  const TERM_HOSTS = {
    agy: document.getElementById("xterm-agy"),
    opencode: document.getElementById("xterm-opencode"),
    shell: document.getElementById("xterm-shell"),
  };
  const TERM_SLOTS = {};
  const termPadPrimary = document.getElementById("term-pad-primary");
  const termPadSecondary = document.getElementById("term-pad-secondary");
  const AGENT_LABELS = {
    agy: "ANTIGRAVITY (agy)",
    opencode: "OPENCODE",
    shell: "SHELL",
  };

  function allAgentIds() {
    return ["agy", "opencode", "shell", ...state.customAgents.map((a) => a.id)];
  }

  function ensureTermHost(agent) {
    if (!TERM_HOSTS[agent] && termPadPrimary) {
      const div = document.createElement("div");
      div.id = `xterm-${agent}`;
      div.className = "xterm-host term-inactive";
      termPadPrimary.appendChild(div);
      TERM_HOSTS[agent] = div;
    }
    return TERM_HOSTS[agent];
  }

  function getTermSlot(agent) {
    const hostEl = ensureTermHost(agent);
    if (!TERM_SLOTS[agent] && hostEl) {
      TERM_SLOTS[agent] = new TermSlot(hostEl, agent);
      if (typeof uiFontSize === "number") TERM_SLOTS[agent].term.options.fontSize = uiFontSize;
    }
    return TERM_SLOTS[agent];
  }

  function visibleAgents() {
    if (!state.splitMode) return [state.activeAgent];
    const left = (state.activeAgent && state.activeAgent !== "opencode" && state.activeAgent !== "shell")
      ? state.activeAgent
      : "agy";
    return [left, "opencode"];
  }

  function fitVisibleTerminals() {
    for (const agent of visibleAgents()) {
      const slot = TERM_SLOTS[agent];
      if (slot) slot.fit();
    }
  }

  function disconnectAllTerminals() {
    for (const slot of Object.values(TERM_SLOTS)) slot.disconnect();
  }

  function syncRedrawButton() {
    const btn = document.getElementById("btn-redraw-agent");
    if (!btn) return;
    const vis = visibleAgents();
    const hasTui = vis.some((a) => a !== "shell");
    btn.classList.toggle("hidden", !hasTui);
  }

  function renderAgentTabs() {
    const wrap = document.getElementById("custom-agent-tabs");
    if (!wrap) return;
    wrap.innerHTML = state.customAgents.map((a, idx) => {
      const kbd = idx + 4 <= 9 ? `Alt+${idx + 4}` : "";
      const col = escHtml(a.color || "#4ade80");
      return `
        <button class="agent-tab" data-agent="${escHtml(a.id)}" title="${escHtml(a.command)}${kbd ? " (" + kbd + ")" : ""}">
          <span class="dot" id="dot-${escHtml(a.id)}"></span>
          <svg class="agent-ico" style="color:${col}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polygon points="8 2 14 5.5 14 10.5 8 14 2 10.5 2 5.5 8 2"/><circle cx="8" cy="8" r="1.7"/></svg>
          <span>${escHtml(a.label)}</span>
          <span class="agent-tab-rm" data-rm-agent="${escHtml(a.id)}" title="Remove ${escHtml(a.label)}">✕</span>
        </button>`;
    }).join("");
    for (const a of state.customAgents) {
      AGENT_LABELS[a.id] = `${a.label.toUpperCase()} (${a.command})`;
      ensureTermHost(a.id);
    }
    if (!allAgentIds().includes(state.activeAgent)) {
      state.activeAgent = "agy";
    }
    document.querySelectorAll(".agent-tab").forEach((b) =>
      b.classList.toggle("active", !state.splitMode && b.dataset.agent === state.activeAgent)
    );
  }

  async function refreshAgents() {
    try {
      const data = await apiGet("/api/agents");
      state.customAgents = data.custom || [];
      state.agentPresets = data.presets || [];
      renderAgentTabs();
      if (!document.getElementById("agent-modal-overlay")?.classList.contains("hidden")) {
        renderAgentModal();
      }
      if (state.povMode === "harness") renderPov();
    } catch (_) {}
  }

  function renderAgentModal() {
    const list = document.getElementById("agent-preset-list");
    if (!list) return;
    list.innerHTML = (state.agentPresets || []).map((p) => `
      <div class="agent-preset-row">
        <div class="agent-preset-info">
          <div class="agent-preset-title">
            <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${escHtml(p.color || "#4ade80")}"></span>
            <span>${escHtml(p.label)}</span>
            <span class="agent-preset-badge ${p.installed ? "ok" : "miss"}">${p.installed ? "installed" : "not on PATH"}</span>
          </div>
          <div class="agent-preset-cmd">${escHtml(p.hint || p.command)}</div>
        </div>
        ${p.added
          ? `<button class="btn-tiny" data-switch-preset="${escHtml(p.id)}" style="color:var(--gold)">Open</button>`
          : `<button class="btn-gold" style="flex:none;padding:0 10px;height:23px;font-size:10.5px" data-add-preset="${escHtml(p.id)}">+ Add</button>`}
      </div>`).join("");
  }

  async function openAgentModal() {
    await refreshAgents();
    renderAgentModal();
    document.getElementById("agent-in-label").value = "";
    document.getElementById("agent-in-cmd").value = "";
    document.getElementById("agent-modal-overlay").classList.remove("hidden");
    document.getElementById("agent-in-label").focus();
  }

  async function addCustomAgent(payload) {
    const res = await apiAction("/api/agents", payload, "Could not add agent");
    if (res.ok && res.agent) {
      state.customAgents = res.custom || state.customAgents;
      state.agentPresets = res.presets || state.agentPresets;
      renderAgentTabs();
      document.getElementById("agent-modal-overlay")?.classList.add("hidden");
      switchAgent(res.agent.id);
      toast(`Added ${res.agent.label} (${res.agent.command})`, "ok");
      if (state.povMode === "harness") renderPov();
    }
  }

  async function removeCustomAgent(agentId) {
    const res = await apiDelete(`/api/agents/${encodeURIComponent(agentId)}`);
    if (res.ok) {
      if (TERM_SLOTS[agentId]) {
        TERM_SLOTS[agentId].disconnect();
        try { TERM_SLOTS[agentId].term.dispose(); } catch (_) {}
        delete TERM_SLOTS[agentId];
      }
      if (TERM_HOSTS[agentId]) {
        TERM_HOSTS[agentId].remove();
        delete TERM_HOSTS[agentId];
      }
      delete AGENT_LABELS[agentId];
      state.customAgents = res.custom || [];
      state.agentPresets = res.presets || [];
      if (state.activeAgent === agentId) state.activeAgent = "agy";
      renderAgentTabs();
      syncTerminals();
      saveLayout();
      if (state.povMode === "harness") renderPov();
      toast(`Removed agent ${agentId}`, "ok");
    }
  }

  function syncTerminals() {
    if (!state.activeSessionId) return;
    if (!allAgentIds().includes(state.activeAgent)) state.activeAgent = "agy";
    const grid = document.getElementById("term-grid");
    const slot2 = document.getElementById("slot-secondary");
    const lbl1 = document.getElementById("slot-primary-label");
    const lbl2 = document.getElementById("slot-secondary-label");
    const active = visibleAgents();
    document.querySelectorAll(".agent-tab").forEach((b) =>
      b.classList.toggle("active", !state.splitMode && b.dataset.agent === state.activeAgent)
    );

    if (state.splitMode) {
      const [leftAg, rightAg] = active;
      grid.classList.remove("single");
      grid.classList.add("split");
      slot2.classList.remove("hidden");
      lbl1.textContent = AGENT_LABELS[leftAg] || leftAg.toUpperCase();
      if (lbl2) lbl2.textContent = AGENT_LABELS[rightAg] || rightAg.toUpperCase();
      const rightHost = ensureTermHost(rightAg);
      if (rightHost && rightHost.parentElement !== termPadSecondary) {
        termPadSecondary.appendChild(rightHost);
      }
    } else {
      grid.classList.add("single");
      grid.classList.remove("split");
      slot2.classList.add("hidden");
      lbl1.textContent = AGENT_LABELS[state.activeAgent] || state.activeAgent.toUpperCase();
      if (TERM_HOSTS.opencode && TERM_HOSTS.opencode.parentElement !== termPadPrimary) {
        termPadPrimary.appendChild(TERM_HOSTS.opencode);
      }
    }
    for (const [agent, hostEl] of Object.entries(TERM_HOSTS)) {
      if (!hostEl) continue;
      hostEl.classList.remove("hidden");
      hostEl.classList.toggle("term-inactive", !active.includes(agent));
    }
    for (const agent of active) {
      const slot = getTermSlot(agent);
      if (slot) slot.connect(state.activeSessionId, agent);
    }
    syncRedrawButton();
    requestAnimationFrame(() => requestAnimationFrame(() => {
      for (const agent of active) {
        const slot = TERM_SLOTS[agent];
        if (!slot) continue;
        slot.fit();
        try { slot.term.refresh(0, slot.term.rows - 1); } catch (_) {}
      }
    }));
  }

  function switchAgent(agent) {
    state.splitMode = false;
    document.getElementById("btn-toggle-split").classList.remove("active");
    state.activeAgent = agent;
    syncTerminals();
    saveLayout();
  }

  // ── DEV TASKS BAR & AGENT MACROS ───────────────────────────────────────
  async function refreshTasks() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/tasks?session=${state.activeSessionId}`);
      state.tasks = data.tasks || [];
      const bar = document.getElementById("tasks-bar");
      bar.innerHTML = `<span class="tasks-lbl">RUN</span>` + state.tasks.map((t) =>
        `<button class="task-chip" data-task-cmd="${escHtml(t.cmd)}" title="Run '${escHtml(t.cmd)}' in Shell">▶ ${escHtml(t.short)}</button>`
      ).join("");
    } catch (_) {}
  }

  async function runInShell(cmd) {
    if (!state.activeSessionId) return;
    switchAgent("shell");
    await apiAction(`/api/send-input?session=${state.activeSessionId}`, { agent: "shell", text: cmd + "\r" }, "Could not send command");
    refreshEvents();
  }

  document.getElementById("tasks-bar").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-task-cmd]");
    if (btn) runInShell(btn.dataset.taskCmd);
  });

  function renderMacros() {
    const grid = document.getElementById("macros-grid");
    if (!grid) return;
    grid.innerHTML = (state.macros || []).map((m) => `
      <div class="macro-item">
        <button class="macro-btn" data-macro="${escHtml(m.prompt)}" title="${escHtml(m.prompt)}">${escHtml(m.label)}</button>
        <button class="macro-del" data-macro-del="${escHtml(m.id)}" title="Delete macro">✕</button>
      </div>`).join("");
  }

  async function refreshMacros() {
    try {
      const data = await apiGet("/api/macros");
      state.macros = data.macros || [];
      renderMacros();
    } catch (_) {}
  }

  document.getElementById("macros-grid").addEventListener("click", async (ev) => {
    const delBtn = ev.target.closest("[data-macro-del]");
    if (delBtn) {
      ev.stopPropagation();
      const r = await apiDelete(`/api/macros/${encodeURIComponent(delBtn.dataset.macroDel)}`);
      if (r.ok) await refreshMacros();
      return;
    }
    const btn = ev.target.closest("[data-macro]");
    if (!btn || !state.activeSessionId) return;
    const targetAgent = state.activeAgent === "shell" ? "agy" : state.activeAgent;
    if (state.activeAgent === "shell") switchAgent(targetAgent);
    await apiAction(`/api/send-input?session=${state.activeSessionId}`, {
      agent: targetAgent,
      text: btn.dataset.macro + "\r",
    }, "Could not send macro");
    refreshEvents();
  });

  document.getElementById("btn-add-macro").addEventListener("click", () => {
    const box = document.getElementById("macro-add-box");
    box.classList.toggle("hidden");
    if (!box.classList.contains("hidden")) document.getElementById("macro-in-label").focus();
  });
  document.getElementById("btn-macro-cancel").addEventListener("click", () => {
    document.getElementById("macro-add-box").classList.add("hidden");
  });
  document.getElementById("btn-macro-save").addEventListener("click", async () => {
    const lbl = document.getElementById("macro-in-label").value.trim();
    const pr = document.getElementById("macro-in-prompt").value.trim();
    if (!lbl || !pr) { toast("Enter both macro label and prompt"); return; }
    const res = await apiAction("/api/macros", { label: lbl, prompt: pr }, "Could not save macro");
    if (res.ok) {
      document.getElementById("macro-in-label").value = "";
      document.getElementById("macro-in-prompt").value = "";
      document.getElementById("macro-add-box").classList.add("hidden");
      state.macros = res.macros || [];
      renderMacros();
    }
  });

  // ── SESSIONS SIDEBAR ───────────────────────────────────────────────────
  function renderSessions() {
    const list = document.getElementById("sessions-list");
    document.getElementById("session-count").textContent = String(state.sessions.length);

    list.innerHTML = state.sessions.map((s, idx) => {
      const isAct = s.id === state.activeSessionId;
      const agySt = s.agents?.agy || "stopped";
      const ocSt = s.agents?.opencode || "stopped";
      const isWorking = agySt === "working" || ocSt === "working";
      const diffHtml = s.in_git && (s.ins || s.dels)
        ? `<span class="sc-diff"><span class="ins">+${s.ins}</span><span class="del">-${s.dels}</span></span>`
        : (s.changed ? `<span class="sc-diff" style="color:var(--gold)">${s.changed} mod</span>` : "");
      const closeBtn = state.sessions.length > 1
        ? `<button class="sc-close" data-del="${s.id}" title="Close session">✕</button>` : "";
      const kbdBadge = idx < 9 ? `<span class="sc-kbd">${idx + 1}</span>` : "";
      const actLine = isAct && state.events[0]
        ? `<div class="sc-activity">${escHtml(state.events[0].msg)}</div>` : "";
      return `
        <div class="session-card ${isAct ? "active" : ""} ${isWorking ? "has-working" : ""}" data-sid="${s.id}">
          <div class="sc-top">
            <span class="sc-name">${escHtml(s.name)}</span>
            <span class="sc-right">${kbdBadge}${closeBtn}</span>
          </div>
          <div class="sc-path">${escHtml(s.short_path)}</div>
          <div class="sc-meta">
            <span class="sc-branch">${s.branch ? "⎇ " + escHtml(s.branch) : "local"}</span>
            ${diffHtml}
          </div>
          <div class="sc-agents">
            <span class="agent-badge ${agySt}">${SVG_AGENT.agy} agy·${agySt === "working" ? "live" : agySt}</span>
            <span class="agent-badge ${ocSt}">${SVG_AGENT.opencode} oc·${ocSt === "working" ? "live" : ocSt}</span>
          </div>
          ${actLine}
        </div>`;
    }).join("");

    const cur = state.sessions.find((x) => x.id === state.activeSessionId);
    if (cur) {
      if (cur.statuses) state.gitStatuses = cur.statuses;
      for (const ag of allAgentIds()) {
        const dot = document.getElementById(`dot-${ag}`);
        if (dot) dot.className = `dot ${cur.agents?.[ag] || ""}`;
      }
      document.getElementById("active-branch-pill").textContent = cur.branch ? `⎇ ${cur.branch}` : cur.name;
      const gbadge = document.getElementById("git-tab-badge");
      if (gbadge) {
        gbadge.textContent = cur.changed > 0 ? String(cur.changed) : "";
        gbadge.classList.toggle("hidden", !(cur.changed > 0));
      }
      renderPovTabs();
    }
  }

  async function selectSession(sid) {
    if (!sid || sid === state.activeSessionId) return;
    if (state.uiStateLoaded) {
      const prev = activeSessionObj();
      if (prev?.path) {
        if (!state.uiState.workspaces || typeof state.uiState.workspaces !== "object") state.uiState.workspaces = {};
        state.uiState.workspaces[prev.path] = snapshotWorkspaceState(prev.path);
      }
    }
    disconnectAllTerminals();
    state.activeSessionId = sid;
    state.selectedFile = null;
    state.openTabs = [];
    state.fileCache = null;
    state.fileMemHistory = null;
    state.persystSearchResults = null;
    state.persystContextPack = null;
    state.persystConsolidation = null;
    state.persystRoi = null;
    state.persystError = "";
    state.architecturesData = null;
    state.commitPreview = null;
    state.openDirs.clear();
    mapCollapsed.clear();
    lastGraphSig = "";
    lastRenderedPovMode = null;
    povPendingBgRender = false;
    clearTimeout(povPendingBgTimer);
    povPendingBgTimer = null;
    for (const k of Object.keys(povDataSigs)) delete povDataSigs[k];
    const cur = activeSessionObj();
    if (cur?.path) restoreWorkspaceState(cur.path);
    renderSessions();
    syncTerminals();
    saveUiState(true);
    const jobs = [refreshTree(), refreshGraph(), refreshTasks(), refreshEvents(), refreshTokens(), refreshMcp(), refreshHarness(), refreshPersyst(state.povMode === "persyst")];
    if (state.mapMode === "architectures") jobs.push(refreshArchitectures());
    if (state.selectedFile) jobs.push(openFileInPov(state.selectedFile, null, false));
    else jobs.push(pollLatestFile(true));
    await Promise.all(jobs);
    if (state.povMode === "git") refreshGitPanel();
    if (state.povMode === "stats") refreshStatsPanel();
    if (["tokens", "mcp", "harness", "persyst"].includes(state.povMode)) renderPov();
  }

  document.getElementById("sessions-list").addEventListener("click", async (ev) => {
    const delBtn = ev.target.closest("[data-del]");
    if (delBtn) {
      ev.stopPropagation();
      if (!confirm("Close this session and stop its agents?")) return;
      try {
        const r = await apiDelete(`/api/sessions/${delBtn.dataset.del}`);
        if (!r.ok) toast((await r.json().catch(() => ({}))).error || "Failed to close session");
      } catch (e) {
        toast(`Failed to close session: ${e.message || e}`);
      }
      await refreshSessions();
      return;
    }
    const card = ev.target.closest("[data-sid]");
    if (card) await selectSession(card.dataset.sid);
  });

  // ── LOCALHOST SERVERS ──────────────────────────────────────────────────
  async function refreshLocalhost() {
    try {
      const data = await apiGet("/api/localhost");
      const servers = data.servers || [];
      const pill = document.getElementById("localhost-pill");
      const list = document.getElementById("localhost-list");
      pill.textContent = `${servers.length} live`;
      pill.className = `live-pill ${servers.length ? "live" : "idle"}`;

      if (!servers.length) {
        list.innerHTML = `<div class="lh-empty">No dev servers listening (3000–9999)</div>`;
        return;
      }
      list.innerHTML = servers.map((sv) => {
        const mem = sv.rss_mb != null ? ` · ${sv.rss_mb}M` : "";
        return `
          <div class="lh-card">
            <div class="lh-left">
              <span class="lh-dot"></span>
              <div style="min-width:0">
                <div class="lh-port">:${sv.port}</div>
                <div class="lh-tag">${escHtml(sv.proc)}${mem}</div>
              </div>
            </div>
            <div class="lh-btns">
              <button class="lh-open" data-url="${escHtml(sv.url)}" title="Open in browser">↗</button>
              ${sv.pid ? `<button class="lh-kill" data-kill-pid="${sv.pid}" title="Kill pid ${sv.pid}">✕</button>` : ""}
            </div>
          </div>`;
      }).join("");
    } catch (_) {}
  }

  document.getElementById("localhost-list").addEventListener("click", async (ev) => {
    const openBtn = ev.target.closest("[data-url]");
    if (openBtn) { apiAction("/api/open-url", { url: openBtn.dataset.url }, "Could not open browser"); return; }
    const killBtn = ev.target.closest("[data-kill-pid]");
    if (killBtn) {
      const pid = Number(killBtn.dataset.killPid);
      if (!confirm(`Kill process ${pid}?`)) return;
      const res = await apiAction("/api/kill-port", { pid }, "Could not kill process");
      if (res.ok) setTimeout(() => { refreshLocalhost(); refreshEvents(); }, 400);
    }
  });

  // ── EXPLORER + RIPGREP SEARCH ──────────────────────────────────────────
  function fileIcon(name) {
    const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
    const colorMap = {
      ts: "#56d4ff", tsx: "#56d4ff", js: "#e0af68", jsx: "#f59e0b", mjs: "#e0af68", cjs: "#e0af68",
      py: "#7aa2f7", html: "#f7768e", svg: "#f7768e", css: "#bb9af7", scss: "#bb9af7",
      json: "#e0af68", md: "#9ece6a", mdc: "#9ece6a", sql: "#2ac3de", rs: "#ff9e64",
      go: "#56d4ff", sh: "#9ece6a", zsh: "#9ece6a", yml: "#bb9af7", yaml: "#bb9af7", toml: "#ff9e64",
    };
    const col = colorMap[ext] || "#67728e";
    if (ext === "json" || ext === "jsonc") {
      return `<svg class="file-svg" viewBox="0 0 16 16" fill="none" stroke="${col}" stroke-width="1.5" stroke-linecap="round"><path d="M5.5 3.5c-1 0-1.5.5-1.5 1.5v1.6c0 .8-.5 1.4-1.2 1.4.7 0 1.2.6 1.2 1.4V11c0 1 .5 1.5 1.5 1.5"/><path d="M10.5 3.5c1 0 1.5.5 1.5 1.5v1.6c0 .8.5 1.4 1.2 1.4-.7 0-1.2.6-1.2 1.4V11c0 1-.5 1.5-1.5 1.5"/></svg>`;
    }
    if (ext === "md" || ext === "mdc" || ext === "txt") {
      return `<svg class="file-svg" viewBox="0 0 16 16" fill="none" stroke="${col}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 2.5h6l3 3v8h-9z"/><line x1="5.5" y1="8.5" x2="10.5" y2="8.5"/><line x1="5.5" y1="11" x2="9" y2="11"/></svg>`;
    }
    if (ext === "sh" || ext === "zsh") {
      return `<svg class="file-svg" viewBox="0 0 16 16" fill="none" stroke="${col}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 5 6.8 8 3.5 11"/><line x1="8.2" y1="11" x2="12.5" y2="11"/></svg>`;
    }
    if (ext === "sql" || ext === "db") {
      return `<svg class="file-svg" viewBox="0 0 16 16" fill="none" stroke="${col}" stroke-width="1.4"><ellipse cx="8" cy="4.2" rx="4.5" ry="1.8"/><path d="M3.5 4.2v7.6c0 1 2 1.8 4.5 1.8s4.5-.8 4.5-1.8V4.2"/><path d="M3.5 8c0 1 2 1.8 4.5 1.8s4.5-.8 4.5-1.8"/></svg>`;
    }
    if (["js","jsx","ts","tsx","py","html","css","scss","rs","go"].includes(ext)) {
      return `<svg class="file-svg" viewBox="0 0 16 16" fill="none" stroke="${col}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 4.5 2.5 8l3 3.5"/><path d="M10.5 4.5 13.5 8l-3 3.5"/><line x1="9" y1="3.5" x2="7" y2="12.5" stroke-opacity="0.7"/></svg>`;
    }
    return `<svg class="file-svg" viewBox="0 0 16 16" fill="none" stroke="${col}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 2.5h5.5l2.5 2.5v8.5H4z"/><path d="M9.5 2.5V5H12"/></svg>`;
  }

  function renderTreeNodes(nodes, depth) {
    let html = "";
    for (const n of nodes) {
      const pad = 6 + depth * 12;
      if (n.type === "dir") {
        const open = state.openDirs.has(n.path);
        const badge = n.mod_count ? `<span class="tree-badge dir">${n.mod_count}</span>` : "";
        html += `
          <div class="tree-row" data-dir="${escHtml(n.path)}" style="padding-left:${pad}px">
            <div class="tree-left">
              <span class="tree-arrow">${open ? "▾" : "▸"}</span>
              <span class="tree-name" style="color:${n.mod_count ? "#e2e8f5" : "#9aa5be"}">${escHtml(n.name)}</span>
            </div>
            ${badge}
          </div>`;
        if (open && n.children) html += renderTreeNodes(n.children, depth + 1);
      } else {
        const sel = state.selectedFile === n.path ? "selected" : "";
        let bHtml = "";
        if (n.status) {
          const cls = n.status === "??" ? "NEW" : n.status[0];
          const txt = n.status === "??" ? "U" : n.status[0];
          bHtml = `<span class="tree-badge ${cls}">${txt}</span>`;
        }
        html += `
          <div class="tree-row ${sel}" data-file="${escHtml(n.path)}" style="padding-left:${pad + 10}px">
            <div class="tree-left">
              ${fileIcon(n.name)}
              <span class="tree-name" style="color:${n.status ? "#e6ecf7" : ""}">${escHtml(n.name)}</span>
            </div>
            ${bHtml}
          </div>`;
      }
    }
    return html;
  }

  async function refreshTree() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/tree?session=${state.activeSessionId}`);
      const treeEl = document.getElementById("file-tree");
      const scrollTop = treeEl.scrollTop;
      state.treeData = data;
      if (data.statuses) state.gitStatuses = data.statuses;
      state.flatFiles = flattenFiles(data.tree || [], []);
      renderPovTabs();
      document.getElementById("explorer-root").textContent = data.root || "";
      document.getElementById("explorer-stats").innerHTML =
        (data.ins || data.dels) ? `<span class="ins">+${data.ins}</span><span class="del">-${data.dels}</span>` : "";
      if (data.truncated) {
        document.getElementById("explorer-stats").insertAdjacentHTML(
          "beforeend",
          `<span class="tree-trunc" title="Tree limited to ${data.max_entries || 400} entries / depth 4">TRUNC</span>`
        );
      }
      if (state.openDirs.size === 0 && data.tree) {
        for (const n of data.tree) {
          if (n.type === "dir" && n.mod_count > 0) state.openDirs.add(n.path);
        }
      }
      treeEl.innerHTML = renderTreeNodes(data.tree || [], 0);
      treeEl.scrollTop = scrollTop;
    } catch (_) {}
  }

  document.getElementById("file-tree").addEventListener("click", (ev) => {
    const dirRow = ev.target.closest("[data-dir]");
    if (dirRow) {
      const d = dirRow.dataset.dir;
      if (state.openDirs.has(d)) state.openDirs.delete(d);
      else state.openDirs.add(d);
      document.getElementById("file-tree").innerHTML = renderTreeNodes(state.treeData?.tree || [], 0);
      saveUiState(false);
      return;
    }
    const fileRow = ev.target.closest("[data-file]");
    if (fileRow) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      setPovMode("code");
      openFileInPov(fileRow.dataset.file);
    }
  });

  function setExpMode(mode, persist = true) {
    state.expMode = mode;
    document.getElementById("btn-exp-files").classList.toggle("active", mode === "files");
    document.getElementById("btn-exp-search").classList.toggle("active", mode === "search");
    document.getElementById("exp-files-view").classList.toggle("hidden", mode !== "files");
    document.getElementById("exp-search-view").classList.toggle("hidden", mode !== "search");
    if (mode === "search") {
      document.getElementById("explorer-pane").classList.remove("hidden");
      document.getElementById("btn-toggle-explorer")?.classList.add("active");
      document.getElementById("rg-input").focus();
    }
    if (persist) saveUiState(false);
  }
  document.getElementById("btn-exp-files").addEventListener("click", () => setExpMode("files"));
  document.getElementById("btn-exp-search").addEventListener("click", () => setExpMode("search"));

  let rgTimer = null;
  document.getElementById("rg-input").addEventListener("input", (ev) => {
    clearTimeout(rgTimer);
    const q = ev.target.value.trim();
    rgTimer = setTimeout(async () => {
      const resEl = document.getElementById("rg-results");
      const cntEl = document.getElementById("rg-count");
      if (q.length < 2) {
        cntEl.textContent = "";
        resEl.innerHTML = `<div class="diff-empty">Type 2+ chars to search with ripgrep (<code>rg</code>)</div>`;
        return;
      }
      const data = await apiGet(`/api/search?session=${state.activeSessionId}&q=${encodeURIComponent(q)}`);
      const hits = data.matches || [];
      cntEl.textContent = `${hits.length}`;
      if (!hits.length) {
        resEl.innerHTML = `<div class="diff-empty">No matches for "${escHtml(q)}"</div>`;
        return;
      }
      resEl.innerHTML = hits.map((h) => `
        <div class="rg-hit" data-rg-file="${escHtml(h.path)}" data-rg-line="${h.line}">
          <div class="rg-loc">${escHtml(h.path)}:<b style="color:var(--gold)">${h.line}</b></div>
          <div class="rg-txt">${escHtml(h.text)}</div>
        </div>`).join("");
    }, 180);
  });

  document.getElementById("rg-results").addEventListener("click", (ev) => {
    const hit = ev.target.closest("[data-rg-file]");
    if (!hit) return;
    state.followAI = false;
    document.getElementById("btn-follow-ai").classList.remove("active");
    setPovMode("code");
    openFileInPov(hit.dataset.rgFile, Number(hit.dataset.rgLine));
  });

  // ── AI POV: CODE / DIFF / GIT / STATS ──────────────────────────────────
  const KW_SET = new Set([
    "import","export","from","default","const","let","var","function","return","async","await",
    "if","else","for","while","switch","case","break","continue","try","catch","finally","throw",
    "class","extends","new","this","super","typeof","instanceof","in","of","true","false","null",
    "undefined","def","elif","pass","with","as","yield","lambda","None","True","False","and","or","not",
    "fn","pub","struct","enum","impl","trait","match","mut","use","mod","crate","select","create",
    "table","primary","key","references","integer","text","boolean","where","interface","type",
    "readonly","private","public","package","func","go","defer","chan",
  ]);

  function highlightLine(raw, ext) {
    let s = escHtml(raw);
    if (ext === ".py" || ext === ".sh" || ext === ".yml" || ext === ".yaml" || ext === ".toml") {
      s = s.replace(/(#.*)$/, '<span class="tok-com">$1</span>');
    } else if (ext === ".sql") {
      s = s.replace(/(--.*)$/, '<span class="tok-com">$1</span>');
    } else {
      s = s.replace(/(\/\/.*)$/, '<span class="tok-com">$1</span>');
    }
    if (ext === ".html" || ext === ".xml" || ext === ".svg") {
      s = s.replace(/(&lt;\/?)([a-zA-Z0-9_-]+)/g, '$1<span class="tok-tag">$2</span>');
    }
    s = s.replace(/(&quot;[^&]*?&quot;|'[^']*?')/g, '<span class="tok-str">$1</span>');
    if (ext === ".json" || ext === ".jsonc") {
      s = s.replace(/(<span class="tok-str">&quot;[^&]*?&quot;<\/span>)(\s*:)/g, '<span class="tok-key">$1</span>$2');
    }
    s = s.replace(/(<[^>]+>)|(\b[A-Za-z_][A-Za-z0-9_]*\b)|(\b\d+(?:\.\d+)?\b)/g, (m, tag, word, num) => {
      if (tag) return tag;
      if (num) return `<span class="tok-num">${num}</span>`;
      if (word && KW_SET.has(word.toLowerCase()) && (KW_SET.has(word) || ext === ".sql")) {
        return `<span class="tok-kw">${word}</span>`;
      }
      return m;
    });
    return s;
  }

  function renderDiffHtml(diffText) {
    return diffText.split("\n").map((l, i) => {
      let cls = "";
      if (l.startsWith("+") && !l.startsWith("+++")) cls = "diff-add";
      else if (l.startsWith("-") && !l.startsWith("---")) cls = "diff-del";
      else if (l.startsWith("@@")) cls = "diff-hunk";
      return `<div class="code-line ${cls}"><span class="code-ln">${i + 1}</span><span class="code-txt">${escHtml(l)}</span></div>`;
    }).join("");
  }

  let povScrollingUntil = 0;
  let lastUserPovScrollAt = 0;
  let povPendingBgRender = false;
  let povPendingBgTimer = null;
  let lastRenderedPovMode = null;
  const povDataSigs = {};

  function isPovUserBusy() {
    if (Date.now() < povScrollingUntil) return true;
    const viewer = document.getElementById("pov-viewer");
    const ae = document.activeElement;
    if (viewer && ae && viewer.contains(ae) && ae.tagName === "SELECT") return true;
    return false;
  }

  function flushPendingPovRender() {
    if (!povPendingBgRender) return;
    if (isPovUserBusy()) {
      clearTimeout(povPendingBgTimer);
      povPendingBgTimer = setTimeout(flushPendingPovRender, 240);
      return;
    }
    povPendingBgRender = false;
    clearTimeout(povPendingBgTimer);
    povPendingBgTimer = null;
    renderPov();
  }

  function scheduleBackgroundPovRender() {
    if (isPovUserBusy()) {
      povPendingBgRender = true;
      clearTimeout(povPendingBgTimer);
      povPendingBgTimer = setTimeout(flushPendingPovRender, 260);
      return;
    }
    renderPov();
  }

  function renderPovIfChanged(mode, payload) {
    let sig = "";
    try { sig = JSON.stringify(payload ?? null); } catch (_) { sig = String(Date.now()); }
    if (state.povMode !== mode) {
      povDataSigs[mode] = sig;
      return;
    }
    if (lastRenderedPovMode === mode && povDataSigs[mode] === sig) return;
    povDataSigs[mode] = sig;
    scheduleBackgroundPovRender();
  }

  function scrollPovToElement(el) {
    const viewer = document.getElementById("pov-viewer");
    if (!viewer || !el || !viewer.contains(el)) return;
    const vRect = viewer.getBoundingClientRect();
    const eRect = el.getBoundingClientRect();
    const targetTop = viewer.scrollTop + (eRect.top - vRect.top) - (viewer.clientHeight / 2) + (eRect.height / 2);
    viewer.scrollTop = Math.max(0, targetTop);
  }

  function setPovMode(mode, persist = true) {
    const modeChanged = state.povMode !== mode;
    state.povMode = mode;
    state.commitPreview = null;
    povPendingBgRender = false;
    clearTimeout(povPendingBgTimer);
    povPendingBgTimer = null;
    for (const m of ["code", "diff", "git", "stats", "tokens", "mcp", "harness", "persyst"]) {
      document.getElementById(`btn-mode-${m}`)?.classList.toggle("active", m === mode);
    }
    if (mode === "git") {
      if (state.gitData) renderPov();
      refreshGitPanel();
    } else if (mode === "stats") {
      if (state.statsData) renderPov();
      refreshStatsPanel();
    } else if (mode === "tokens") {
      if (state.tokensData) renderPov();
      refreshTokens();
      refreshPersystRoi();
    } else if (mode === "mcp") {
      if (state.mcpData) renderPov();
      refreshMcp();
    } else if (mode === "harness") {
      if (state.harnessData) renderPov();
      refreshHarness();
    } else if (mode === "persyst") {
      if (state.persystData) renderPov();
      refreshPersyst(true);
    } else {
      renderPov();
    }
    renderPovTabs();
    const pov = document.getElementById("pov-viewer");
    if (pov) {
      if (modeChanged) pov.scrollTop = 0;
      pov.classList.remove("pov-enter");
      void pov.offsetWidth;
      pov.classList.add("pov-enter");
    }
    if (persist) saveUiState(false);
  }

  async function refreshPersyst(eager = false) {
    if (!state.activeSessionId) return;
    const needWake = eager && !state.persystData?.status?.running;
    if (needWake) {
      state.persystLoading = true;
      if (state.povMode === "persyst") renderPov();
    }
    try {
      const data = await apiGet(
        `/api/persyst/overview?session=${state.activeSessionId}&sort=${state.persystSort}&eager=${eager ? 1 : 0}`
      );
      state.persystData = data;
      if (data?.roi) state.persystRoi = data.roi;
      state.persystError = data?.error || "";
      state.persystLoading = false;
      const sf = document.getElementById("sf-persyst");
      if (sf && data?.status) {
        const st = data.status;
        if (!st.installed) {
          sf.textContent = "Memory (off)";
        } else if (data.error) {
          sf.textContent = "Memory · err";
        } else {
          const cnt = (data.memories || []).length;
          const pct = data.roi?.per_query_benchmark?.selective_savings_pct;
          const pctTxt = pct > 0 ? ` · -${Math.round(pct)}% tok` : "";
          sf.textContent = cnt > 0 ? `Memory · ${cnt}${pctTxt}` : (st.running ? "Memory · live" : (st.db_exists ? "Memory · standby" : "Memory · ready"));
        }
      }
      renderPovIfChanged("persyst", { data, roi: state.persystRoi, err: state.persystError, loading: state.persystLoading, sort: state.persystSort });
      if (state.povMode === "tokens" && data?.roi) renderPov();
    } catch (e) {
      state.persystLoading = false;
      state.persystError = String(e?.message || e || "Connection error");
      const sf = document.getElementById("sf-persyst");
      if (sf) sf.textContent = "Memory · err";
      renderPovIfChanged("persyst", { data: state.persystData, roi: state.persystRoi, err: state.persystError, loading: false, sort: state.persystSort });
    }
  }

  async function refreshPersystRoi() {
    if (!state.activeSessionId) return;
    try {
      const res = await apiGet(`/api/persyst/roi?session=${state.activeSessionId}`);
      if (res?.ok && res.roi) {
        state.persystRoi = res.roi;
        if (state.povMode === "tokens" || state.povMode === "persyst") renderPov();
      }
    } catch (_) {}
  }

  function renderPersystRoiCard(roi, compact = false) {
    if (!roi) return "";
    const ret = roi.retrieval || {};
    const corp = roi.corpus || {};
    const pq = roi.per_query_benchmark || {};
    const rules = roi.rules_context || {};
    const verdict = roi.verdict || "NO_DATA";
    const vCol = verdict === "STRONG_SAVING" ? "var(--green)" : (verdict === "MODEST_SAVING" ? "var(--gold)" : (verdict === "OVERHEAD" ? "var(--red)" : "var(--text-mute)"));
    const vTag = verdict === "STRONG_SAVING" ? "SELECTIVE OK" : (verdict === "MODEST_SAVING" ? "MODEST" : (verdict === "OVERHEAD" ? "OVERHEAD" : "NO DATA"));
    const savePct = Math.max(0, Math.min(100, Number(pq.selective_savings_pct || 0)));
    const rec = (roi.recommendations || [])[0] || "";
    const rulesReady = Boolean(rules.found);
    return `
      <div class="harness-card" style="border-color:rgba(74,222,128,0.28)">
        <div class="git-sec-hdr">
          <span>PERSYST CONTEXT EFFICIENCY <b style="color:${vCol};margin-left:4px">● ${vTag}</b></span>
          <div style="display:flex;gap:4px">
            ${compact ? `<button id="btn-tok-open-mem" class="btn-tiny">Open Mem</button>` : ""}
            ${!rulesReady ? `<button data-ps-init="1" class="btn-tiny" style="color:var(--gold);border-color:rgba(224,175,104,0.45)" title="Create .agents/AGENTS.md Active Context so agents avoid extra search tool calls">⚡ Init Rules</button>` : ""}
            <button id="btn-ps-optimize" class="btn-tiny" style="color:var(--green);border-color:rgba(74,222,128,0.45)" title="Compress verbose summaries and refresh AGENTS.md Active Context">⚡ Optimize</button>
          </div>
        </div>
        <div class="stat-kpis" style="margin-top:4px">
          <div class="kpi-card">
            <div class="kpi-val" style="color:${verdict === "OVERHEAD" ? "var(--amber)" : "var(--green)"}">${fmtTokens(ret.combined_saved_tokens || 0)}</div>
            <div class="kpi-lbl">vs Full DB Dump</div>
            <div class="tok-kpi-sub">${ret.combined_savings_pct || 0}% selective · ${ret.total_calls || 0} calls</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-val" style="color:var(--cyan)">${fmtTokens(pq.optimized_compact_wire_tokens || 0)}</div>
            <div class="kpi-lbl">Per-Query Payload</div>
            <div class="tok-kpi-sub">vs ${fmtTokens(pq.full_corpus_tokens || 0)} corpus (-${pq.wire_savings_pct || 0}% vs verbose)</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-val" style="color:${rulesReady ? "var(--green)" : "var(--amber)"}">${rulesReady ? `${fmtTokens(rules.injected_tokens || 0)}/t` : "Off"}</div>
            <div class="kpi-lbl">Active Rules File</div>
            <div class="tok-kpi-sub">${rulesReady ? "Zero-tool-call AGENTS.md" : "Init rules to skip tool calls"}</div>
          </div>
        </div>
        <div class="tok-ratio-bar" style="margin-top:6px" title="Selective retrieval vs full DB dump: ${savePct}%">
          <div style="width:${savePct}%;background:${verdict === "OVERHEAD" ? "var(--amber)" : "var(--green)"}"></div>
          <div style="width:${100 - savePct}%;background:rgba(148,163,184,0.25)"></div>
        </div>
        <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-top:5px;font-size:10px;color:var(--text-dim)">
          <span>${corp.active_memories || 0} active (${fmtTokens(corp.raw_active_tokens || 0)} tok) · ${corp.archived_memories || 0} stale blocked</span>
          <span>Summary -${corp.summary_compression_pct || 0}% · ${ret.duplicates_avoided || 0} dedups</span>
        </div>
        <div style="margin-top:4px;font-size:9.5px;color:var(--text-mute)">Note: savings compare compact recall vs dumping the whole DB; eager MCP tool schemas still add prompt tokens per turn.</div>
        ${rec ? `<div style="margin-top:3px;font-size:10px;color:var(--text-dim)">→ ${escHtml(rec)}</div>` : ""}
      </div>`;
  }

  function parseMemoryCategory(content) {
    const m = String(content || "").match(/^(Decision|Rule|Config|Architecture|Stack|Preference|Note):/i);
    return m ? m[1] : "Memory";
  }

  async function refreshHarness() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/harness?session=${state.activeSessionId}`);
      state.harnessData = data;
      if (!state.harnessLoopCmd && state.tasks?.length) {
        const testTask = state.tasks.find((t) => /test|check|lint|pytest/i.test(t.cmd)) || state.tasks[0];
        if (testTask) state.harnessLoopCmd = testTask.cmd;
      }
      renderPovIfChanged("harness", data);
    } catch (_) {}
  }

  async function refreshGitPanel() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/git?session=${state.activeSessionId}`);
      state.gitData = data;
      renderPovIfChanged("git", data);
    } catch (_) {}
  }

  async function refreshStatsPanel() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/stats?session=${state.activeSessionId}`);
      state.statsData = data;
      renderPovIfChanged("stats", data);
    } catch (_) {}
  }

  async function refreshTokens() {
    try {
      const qs = state.activeSessionId ? `?session=${state.activeSessionId}` : "";
      const t = await apiGet(`/api/tokens${qs}`);
      state.tokensData = t;
      const tokEl = document.getElementById("hud-tok");
      const ctxEl = document.getElementById("hud-ctx");
      const wrapEl = document.getElementById("hud-tok-wrap");
      if (tokEl && t) {
        if (t.total_all > 0) {
          tokEl.textContent = fmtTokens(t.active_ctx || t.total_24h);
          tokEl.className = `hm-val ${t.active_ctx > 180000 ? "hot" : t.active_ctx > 110000 ? "warn" : "tok-val"}`;
          if (ctxEl) {
            ctxEl.textContent = t.cache_hit_pct > 0 ? `·${Math.round(t.cache_hit_pct)}%⚡` : `·24h:${fmtTokens(t.total_24h)}`;
          }
          if (wrapEl) {
            wrapEl.title = `Context: ${fmtTokens(t.active_ctx)} (${t.active_model})\n24h Total: ${fmtTokens(t.total_24h)} · Cache Hit: ${t.cache_hit_pct}%\nClick to open Token Telemetry`;
          }
        } else {
          tokEl.textContent = "0";
          tokEl.className = "hm-val mono-dim";
          if (ctxEl) ctxEl.textContent = "";
        }
      }
      renderPovIfChanged("tokens", t);
    } catch (_) {}
  }

  async function refreshMcp() {
    try {
      const qs = state.activeSessionId ? `?session=${state.activeSessionId}` : "";
      const m = await apiGet(`/api/mcp${qs}`);
      state.mcpData = m;
      const sfMcp = document.getElementById("sf-mcp");
      if (sfMcp && m?.summary) {
        const s = m.summary;
        sfMcp.textContent = s.tools_total ? `MCP ${s.enabled}/${s.total} · ${s.tools_total}t` : `MCP ${s.enabled}/${s.total}`;
      }
      renderPovIfChanged("mcp", m);
    } catch (_) {}
  }

  const MCP_PRESETS = [
    { name: "filesystem", transport: "stdio", command: "npx", args: "-y @modelcontextprotocol/server-filesystem .", url: "" },
    { name: "github", transport: "stdio", command: "npx", args: "-y @modelcontextprotocol/server-github", url: "" },
    { name: "context7", transport: "stdio", command: "npx", args: "-y @upstash/context7-mcp@latest", url: "" },
    { name: "playwright", transport: "stdio", command: "npx", args: "-y @playwright/mcp@latest", url: "" },
    { name: "fetch", transport: "stdio", command: "uvx", args: "mcp-server-fetch", url: "" },
    { name: "sqlite", transport: "stdio", command: "uvx", args: "mcp-server-sqlite --db-path ./data.db", url: "" },
  ];

  function capturePovState() {
    const viewer = document.getElementById("pov-viewer");
    const sameMode = lastRenderedPovMode === state.povMode;
    if (!sameMode) {
      return { focusId: null, fields: {}, scrollTop: 0, resetScroll: true };
    }
    const ae = document.activeElement;
    const snap = {
      focusId: ae && viewer.contains(ae) ? ae.id : null,
      fields: {},
      scrollTop: viewer.scrollTop,
      resetScroll: false,
    };
    viewer.querySelectorAll("input, select, textarea").forEach((el) => {
      if (!el.id) return;
      const isCheck = el.type === "checkbox" || el.type === "radio";
      const canSel = el.tagName === "TEXTAREA" || ["text", "search", "url", "tel", "password"].includes(el.type);
      let start = null, end = null;
      if (canSel) {
        try { start = el.selectionStart; end = el.selectionEnd; } catch (_) {}
      }
      snap.fields[el.id] = {
        value: el.value,
        checked: isCheck ? el.checked : undefined,
        start,
        end,
      };
    });
    return snap;
  }

  function restorePovState(snap) {
    if (!snap) return;
    const viewer = document.getElementById("pov-viewer");
    if (snap.resetScroll) {
      viewer.scrollTop = 0;
      return;
    }
    for (const [id, f] of Object.entries(snap.fields)) {
      const el = document.getElementById(id);
      if (!el) continue;
      if (f.checked !== undefined) {
        el.checked = f.checked;
      } else if (el.value !== f.value) {
        el.value = f.value;
      }
    }
    if (snap.focusId) {
      const el = document.getElementById(snap.focusId);
      if (el) {
        try { el.focus({ preventScroll: true }); } catch (_) { el.focus(); }
        const f = snap.fields[snap.focusId];
        if (f && f.start != null && el.setSelectionRange) {
          try { el.setSelectionRange(f.start, f.end); } catch (_) {}
        }
      }
    }
    viewer.scrollTop = snap.scrollTop;
  }

  function renderPov() {
    const snap = capturePovState();
    lastRenderedPovMode = state.povMode;
    renderPovInner();
    restorePovState(snap);
  }

  function renderPovInner() {
    const viewer = document.getElementById("pov-viewer");

    if (state.povMode === "git") {
      const g = state.gitData;
      document.getElementById("pov-filename").textContent = "Git Control";
      document.getElementById("pov-path").textContent = g?.branch ? `Branch: ${g.branch}` : "Not a git repo";
      document.getElementById("pov-meta").textContent = g?.in_git ? `+${g.ins} -${g.dels}` : "";

      if (state.commitPreview) {
        viewer.innerHTML = `
          <div style="padding:4px 10px 6px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center">
            <span style="color:var(--gold);font-weight:700">Commit ${escHtml(state.commitPreview.hash)}</span>
            <button id="btn-back-git" class="btn-mini">← Back to Git</button>
          </div>
          ${renderDiffHtml(state.commitPreview.diff || "")}`;
        return;
      }

      if (!g || !g.in_git) {
        viewer.innerHTML = `<div class="diff-empty">This workspace is not a Git repository.</div>`;
        return;
      }

      const stagedHtml = g.staged.length
        ? g.staged.map((f) => `
            <div class="git-row">
              <span class="git-row-path" data-git-open="${escHtml(f.path)}"><b style="color:var(--green)">${escHtml(f.code)}</b> ${escHtml(f.path)}</span>
              <div class="git-row-btns"><button class="btn-tiny" data-git-act="unstage" data-git-path="${escHtml(f.path)}">− Unstage</button></div>
            </div>`).join("")
        : `<div style="color:var(--text-mute);font-size:10.5px;padding:2px 0">Nothing staged</div>`;

      const unstagedHtml = g.unstaged.length
        ? g.unstaged.map((f) => `
            <div class="git-row">
              <span class="git-row-path" data-git-open="${escHtml(f.path)}"><b style="color:var(--gold)">${escHtml(f.code)}</b> ${escHtml(f.path)}</span>
              <div class="git-row-btns">
                <button class="btn-tiny" data-git-act="stage" data-git-path="${escHtml(f.path)}">+ Stage</button>
                ${f.code !== "?" ? `<button class="btn-tiny" style="color:var(--red)" data-git-act="discard" data-git-path="${escHtml(f.path)}">↺</button>` : ""}
              </div>
            </div>`).join("")
        : `<div style="color:var(--green);font-size:10.5px;padding:2px 0">✓ Working tree clean</div>`;

      const commitsHtml = (g.commits || []).map((c) => `
        <div class="git-commit-row" data-commit-hash="${escHtml(c.hash)}">
          <span class="gc-hash">${escHtml(c.hash)}</span>
          <span class="gc-msg">${escHtml(c.msg)}</span>
          <span class="gc-ago">${escHtml(c.ago)}</span>
        </div>`).join("");

      const branches = g.branches || (g.branch ? [g.branch] : []);
      const syncHint = (g.ahead || g.behind) ? `<span class="git-sync-badge">↑${g.ahead || 0} ↓${g.behind || 0}</span>` : "";

      viewer.innerHTML = `
        <div class="git-panel">
          <div class="git-toolbar">
            <select id="git-branch-sel" class="git-branch-sel" title="Switch local branch">
              ${branches.map((b) => `<option value="${escHtml(b)}" ${b === g.branch ? "selected" : ""}>⎇ ${escHtml(b)}</option>`).join("")}
            </select>
            ${syncHint}
            <button id="btn-git-new-branch" class="btn-tiny" title="Create and switch to new branch">+Br</button>
            <button class="btn-tiny" data-git-act="pull" title="git pull --ff-only">↓ Pull</button>
            <button class="btn-tiny" data-git-act="push" title="git push">↑ Push</button>
            <button class="btn-tiny" data-git-act="stash" title="Stash uncommitted changes">Stash</button>
            ${g.stash_count ? `<button class="btn-tiny" style="color:var(--gold)" data-git-act="stash_pop" title="Pop latest stash">Pop (${g.stash_count})</button>` : ""}
          </div>
          <div class="git-commit-box">
            <input id="git-commit-msg" type="text" value="${escHtml(state.gitMsgDraft)}" placeholder="Commit message…" spellcheck="false" />
            <button id="btn-git-commit" class="btn-gold">Commit</button>
          </div>
          <div>
            <div class="git-sec-hdr">
              <span>STAGED (${g.staged.length})</span>
              ${g.staged.length ? `<button class="btn-tiny" data-git-act="unstage">Unstage All</button>` : ""}
            </div>
            ${stagedHtml}
          </div>
          <div>
            <div class="git-sec-hdr">
              <span>CHANGES (${g.unstaged.length})</span>
              ${g.unstaged.length ? `<button class="btn-tiny" data-git-act="stage">Stage All</button>` : ""}
            </div>
            ${unstagedHtml}
          </div>
          <div>
            <div class="git-sec-hdr"><span>RECENT COMMITS (click to inspect)</span></div>
            ${commitsHtml}
          </div>
        </div>`;
      return;
    }

    if (state.povMode === "stats") {
      const st = state.statsData;
      document.getElementById("pov-filename").textContent = "Codebase Telemetry";
      document.getElementById("pov-path").textContent = state.treeData?.path || "";
      document.getElementById("pov-meta").textContent = st ? `${st.total_loc.toLocaleString()} LOC` : "";
      if (!st) {
        viewer.innerHTML = `<div class="diff-empty">Scanning repository telemetry…</div>`;
        return;
      }
      const barSegs = (st.langs || []).map((l) => `<div style="width:${l.pct}%;background:${l.color}" title="${l.name} ${l.pct}%"></div>`).join("");
      const legend = (st.langs || []).map((l) => `<span class="lang-item"><i class="lang-dot" style="background:${l.color}"></i>${escHtml(l.name)} <b>${l.pct}%</b></span>`).join("");
      const maxC = Math.max(1, ...(st.commit_days || []).map((d) => d.count));
      const vel = (st.commit_days || []).map((d) => `
        <div class="vel-col" title="${d.day}: ${d.count} commits">
          <div class="vel-bar" style="height:${Math.max(4, Math.round((d.count / maxC) * 30))}px"></div>
          <span class="vel-lbl">${escHtml(d.day)}</span>
        </div>`).join("");

      viewer.innerHTML = `
        <div class="stats-panel">
          <div class="stat-kpis">
            <div class="kpi-card"><div class="kpi-val">${st.total_loc.toLocaleString()}</div><div class="kpi-lbl">Lines of Code</div></div>
            <div class="kpi-card"><div class="kpi-val">${st.total_files.toLocaleString()}</div><div class="kpi-lbl">Total Files</div></div>
            <div class="kpi-card"><div class="kpi-val">${(st.langs || []).length}</div><div class="kpi-lbl">Languages</div></div>
          </div>
          <div>
            <div class="git-sec-hdr"><span>LANGUAGE BREAKDOWN</span></div>
            <div class="lang-bar">${barSegs}</div>
            <div class="lang-legend">${legend}</div>
          </div>
          ${vel ? `<div><div class="git-sec-hdr"><span>COMMIT VELOCITY</span></div><div class="vel-bars">${vel}</div></div>` : ""}
          <div>
            <div class="git-sec-hdr"><span>GIT CHURN HOTSPOTS (LAST 30 COMMITS)</span></div>
            <div class="stat-list">
              ${(st.hotspots || []).map((h) => `<div class="stat-row" data-stat-file="${escHtml(h.path)}"><span>${escHtml(h.path)}</span><span style="color:var(--gold)">${h.commits} commits</span></div>`).join("") || '<div style="color:var(--text-mute)">No git history</div>'}
            </div>
          </div>
          <div>
            <div class="git-sec-hdr"><span>LARGEST FILES</span></div>
            <div class="stat-list">
              ${(st.largest || []).map((f) => `<div class="stat-row" data-stat-file="${escHtml(f.path)}"><span>${escHtml(f.path)}</span><span style="color:var(--cyan)">${f.lines} L</span></div>`).join("")}
            </div>
          </div>
        </div>`;
      return;
    }

    if (state.povMode === "tokens") {
      const tk = state.tokensData;
      document.getElementById("pov-filename").textContent = "Token Telemetry";
      document.getElementById("pov-path").textContent = tk?.active_model ? `Model: ${tk.active_model} (${(tk.active_source || "none").toUpperCase()})` : "Scanning agent logs…";
      document.getElementById("pov-meta").textContent = tk ? `${tk.turns} turns` : "";
      if (!tk) {
        viewer.innerHTML = `<div class="diff-empty">Reading Antigravity & OpenCode token telemetry…</div>`;
        return;
      }

      const tot = Math.max(1, tk.input + tk.cache_read + tk.output);
      const pctIn = ((tk.input / tot) * 100).toFixed(1);
      const pctCr = ((tk.cache_read / tot) * 100).toFixed(1);
      const pctOut = ((tk.output / tot) * 100).toFixed(1);

      const hist = tk.turn_history || [];
      const maxCtx = Math.max(1, ...hist.map((h) => h.ctx || h.total || 1));
      const turnBars = hist.map((h) => {
        const val = h.ctx || h.total || 0;
        const px = Math.max(4, Math.round((val / maxCtx) * 34));
        return `
          <div class="tok-bar-col" title="Step ${h.step}: Context ${fmtTokens(h.ctx)} (in ${fmtTokens(h.inp)} + cache ${fmtTokens(h.cache)} | out ${fmtTokens(h.out)})">
            <div class="tok-bar-fill" style="height:${px}px"></div>
            <span class="vel-lbl">${h.step}</span>
          </div>`;
      }).join("");

      const agy = tk.agy || {};
      const oc = tk.opencode || {};
      const sessHtml = (tk.sessions || []).map((s) => `
        <div class="tok-sess-row" title="${escHtml(s.title)} · ${escHtml(s.model)}">
          <div class="tok-sess-left">
            <span class="tok-pill ${escHtml(s.source)}">${s.source === "agy" ? "AGY" : "OC"}</span>
            ${s.workspace_match ? '<span class="tok-pill ws">WS</span>' : ""}
            <span class="tok-sess-title">${escHtml(s.title)}</span>
          </div>
          <div class="tok-sess-right">
            <span style="color:var(--gold)">${fmtTokens(s.total)}</span>
            <span>${s.turns}t</span>
            <span style="color:var(--text-mute)">${fmtAgo(s.mtime)}</span>
          </div>
        </div>`).join("");

      viewer.innerHTML = `
        <div class="tok-panel">
          <div class="stat-kpis">
            <div class="kpi-card">
              <div class="kpi-val" style="color:var(--cyan)">${fmtTokens(tk.active_ctx)}</div>
              <div class="kpi-lbl">Live Context</div>
              <div class="tok-kpi-sub" title="${escHtml(tk.active_model)}">${escHtml(tk.active_model)}</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-val">${fmtTokens(tk.total_24h)}</div>
              <div class="kpi-lbl">24h Tokens</div>
              <div class="tok-kpi-sub" title="All: ${fmtTokens(tk.total_all)} · ${tk.turns} turns">All: ${fmtTokens(tk.total_all)} · ${tk.turns} turns</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-val" style="color:var(--green)">${tk.cache_hit_pct}%</div>
              <div class="kpi-lbl">Cache Hit</div>
              <div class="tok-kpi-sub">${tk.cost_usd > 0 ? `OC $${tk.cost_usd.toFixed(3)}` : (tk.est_cost_usd > 0 ? `Est $${tk.est_cost_usd.toFixed(3)}` : `MCP calls: ${tk.mcp_calls || 0}`)}</div>
            </div>
          </div>

          <div>
            <div class="git-sec-hdr"><span>TOKEN DISTRIBUTION (INPUT · CACHE · OUTPUT)</span></div>
            <div class="tok-ratio-bar">
              <div style="width:${pctIn}%;background:var(--cyan)" title="Fresh Input: ${fmtTokens(tk.input)} (${pctIn}%)"></div>
              <div style="width:${pctCr}%;background:var(--green)" title="Cache Read: ${fmtTokens(tk.cache_read)} (${pctCr}%)"></div>
              <div style="width:${pctOut}%;background:var(--gold)" title="Output: ${fmtTokens(tk.output)} (${pctOut}%)"></div>
            </div>
            <div class="lang-legend">
              <span class="lang-item"><i class="lang-dot" style="background:var(--cyan)"></i>Input <b>${fmtTokens(tk.input)}</b></span>
              <span class="lang-item"><i class="lang-dot" style="background:var(--green)"></i>Cache <b>${fmtTokens(tk.cache_read)}</b></span>
              <span class="lang-item"><i class="lang-dot" style="background:var(--gold)"></i>Output <b>${fmtTokens(tk.output)}</b></span>
            </div>
          </div>

          <div class="tok-src-grid">
            <div class="tok-src-card ${tk.active_source === "agy" ? "live" : ""}">
              <div class="tok-src-head">
                <span class="tok-src-title">⚡ Antigravity</span>
                <span class="tok-src-badge ${agy.available ? "on" : ""}">${agy.available ? "LIVE" : "IDLE"}</span>
              </div>
              <div class="tok-src-row"><span>Context</span><b>${fmtTokens(agy.active_ctx)}</b></div>
              <div class="tok-src-row"><span>Total</span><b>${fmtTokens(agy.total)}</b></div>
              <div class="tok-src-row"><span>Est. Cost</span><b style="color:var(--gold)">~$${Number(agy.est_cost_usd || 0).toFixed(3)}</b></div>
              <div class="tok-src-row"><span>Cache</span><b style="color:var(--green)">${agy.cache_hit_pct || 0}%</b></div>
              <div class="tok-src-row"><span>Model</span><b style="max-width:100px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escHtml(agy.active_model || "—")}</b></div>
            </div>
            <div class="tok-src-card ${tk.active_source === "opencode" ? "live" : ""}">
              <div class="tok-src-head">
                <span class="tok-src-title">◆ OpenCode</span>
                <span class="tok-src-badge ${oc.available ? "on" : ""}">${oc.available ? "LIVE" : "IDLE"}</span>
              </div>
              <div class="tok-src-row"><span>Context</span><b>${fmtTokens(oc.active_ctx)}</b></div>
              <div class="tok-src-row"><span>Total</span><b>${fmtTokens(oc.total)}</b></div>
              <div class="tok-src-row"><span>Cost</span><b style="color:var(--gold)">$${Number(oc.cost_usd || 0).toFixed(3)}</b></div>
              <div class="tok-src-row"><span>Model</span><b style="max-width:100px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escHtml(oc.active_model || "—")}</b></div>
            </div>
          </div>

          ${renderPersystRoiCard(state.persystRoi || state.persystData?.roi, true)}

          ${turnBars ? `
          <div>
            <div class="git-sec-hdr"><span>CONTEXT GROWTH BY TURN (ACTIVE SESSION)</span><span style="color:var(--cyan)">Peak ${fmtTokens(maxCtx)}</span></div>
            <div class="tok-bars">${turnBars}</div>
          </div>` : ""}

          <div>
            <div class="git-sec-hdr"><span>RECENT AGENT SESSIONS</span></div>
            <div class="stat-list">
              ${sessHtml || '<div style="color:var(--text-mute);font-size:10.5px">No Antigravity or OpenCode transcripts found yet.</div>'}
            </div>
          </div>
        </div>`;
      return;
    }

    if (state.povMode === "mcp") {
      const m = state.mcpData;
      const sum = m?.summary || { total: 0, enabled: 0, tools_total: 0, agy_count: 0, opencode_count: 0, project_count: 0 };
      document.getElementById("pov-filename").textContent = "MCP Server Hub";
      document.getElementById("pov-path").textContent = `AGY (${sum.agy_count}) · OpenCode (${sum.opencode_count}) · Project (${sum.project_count})`;
      document.getElementById("pov-meta").textContent = `${sum.enabled}/${sum.total} active · ${sum.tools_total} tools`;

      const f = state.mcpForm;
      const servers = (m?.servers || []).filter((sv) => state.mcpFilter === "all" || sv.harness === state.mcpFilter);

      const addCardHtml = state.mcpShowAdd ? `
        <div class="mcp-add-card">
          <div class="git-sec-hdr"><span>QUICK PRESETS</span></div>
          <div class="mcp-presets">
            ${MCP_PRESETS.map((p, idx) => `<button class="mcp-preset-chip" data-mcp-preset="${idx}">+ ${escHtml(p.name)}</button>`).join("")}
          </div>
          <div class="mcp-form-row">
            <div class="mcp-field">
              <label>Server Name</label>
              <input id="mcp-in-name" type="text" value="${escHtml(f.name)}" placeholder="e.g. github" spellcheck="false" />
            </div>
            <div class="mcp-field">
              <label>Target Harness</label>
              <select id="mcp-in-target">
                <option value="both" ${f.target === "both" ? "selected" : ""}>Both (AGY + OpenCode)</option>
                <option value="agy-global" ${f.target === "agy-global" ? "selected" : ""}>Antigravity Global</option>
                <option value="opencode-global" ${f.target === "opencode-global" ? "selected" : ""}>OpenCode Global</option>
                <option value="project-mcp" ${f.target === "project-mcp" ? "selected" : ""}>Project .mcp.json</option>
                <option value="agy-workspace" ${f.target === "agy-workspace" ? "selected" : ""}>Project .agents/mcp_config.json</option>
                <option value="opencode-workspace" ${f.target === "opencode-workspace" ? "selected" : ""}>Project opencode.json</option>
              </select>
            </div>
          </div>
          <div class="mcp-form-row">
            <div class="mcp-field">
              <label>Transport</label>
              <select id="mcp-in-transport">
                <option value="stdio" ${f.transport === "stdio" ? "selected" : ""}>Stdio (Local Binary)</option>
                <option value="http" ${f.transport === "http" ? "selected" : ""}>Streamable HTTP (URL)</option>
              </select>
            </div>
            ${f.transport === "http" ? `
            <div class="mcp-field">
              <label>Endpoint URL</label>
              <input id="mcp-in-url" type="text" value="${escHtml(f.url)}" placeholder="https://example.com/mcp" spellcheck="false" />
            </div>` : `
            <div class="mcp-field">
              <label>Command</label>
              <input id="mcp-in-cmd" type="text" value="${escHtml(f.command)}" placeholder="npx / uvx / python3" spellcheck="false" />
            </div>`}
          </div>
          ${f.transport === "stdio" ? `
          <div class="mcp-field">
            <label>Arguments</label>
            <input id="mcp-in-args" type="text" value="${escHtml(f.args)}" placeholder="-y @modelcontextprotocol/server-filesystem ." spellcheck="false" />
          </div>` : ""}
          <div class="mcp-field">
            <label>Environment Variables (KEY=VALUE, one per line)</label>
            <textarea id="mcp-in-env" placeholder="GITHUB_PERSONAL_ACCESS_TOKEN=ghp_..." spellcheck="false">${escHtml(f.env || "")}</textarea>
          </div>
          <div class="mcp-form-footer">
            <span class="mcp-err">${escHtml(f.error || "")}</span>
            <div style="display:flex;gap:5px">
              <button id="btn-mcp-cancel" class="btn-mini">Cancel</button>
              <button id="btn-mcp-save" class="btn-gold" style="padding:0 12px;flex:none">Save MCP</button>
            </div>
          </div>
        </div>` : "";

      const cardsHtml = servers.map((sv) => {
        const key = `${sv.source_id}:${sv.name}`;
        const dotCls = !sv.enabled ? "off" : (sv.bin_ok === false ? "err" : "ok");
        const expanded = state.mcpExpandedTools.has(key);
        const testRes = state.mcpTestResults[key];
        const syncLabel = sv.can_sync_to === "opencode-global" ? "⇄ OC" : (sv.can_sync_to === "agy-global" ? "⇄ AGY" : "");
        const toolsHtml = (expanded && sv.tools?.length) ? `
          <div class="mcp-tools-drawer">
            ${sv.tools.map((t) => `
              <div class="mcp-tool-row">
                <span class="mcp-tool-name">${escHtml(t.name)}</span>
                <span class="mcp-tool-desc">${escHtml(t.description || "")}</span>
              </div>`).join("")}
          </div>` : "";

        return `
          <div class="mcp-card ${sv.enabled ? "" : "disabled"}">
            <div class="mcp-card-top">
              <div class="mcp-card-id">
                <span class="mcp-dot ${dotCls}"></span>
                <span class="mcp-name">${escHtml(sv.name)}</span>
              </div>
              <div class="mcp-badges">
                <span class="mcp-badge ${escHtml(sv.harness)}">${escHtml(sv.source_label)}</span>
                <span class="mcp-badge">${escHtml(sv.transport)}</span>
                ${sv.env_keys?.length ? `<span class="mcp-badge env" title="Configured env keys: ${escHtml(sv.env_keys.join(", "))}">ENV:${sv.env_keys.length}</span>` : ""}
                ${sv.bin_ok === false ? '<span class="mcp-badge miss">BIN MISSING</span>' : ""}
                ${sv.tool_count > 0 ? `<button class="mcp-badge tools" data-mcp-tools="${escHtml(key)}" title="Click to inspect discovered tools">${sv.tool_count} tools ${expanded ? "▾" : "▸"}</button>` : ""}
              </div>
            </div>
            <div class="mcp-preview" title="${escHtml(sv.preview)}">${escHtml(sv.preview || "—")}</div>
            ${testRes ? `<div class="mcp-test-msg ${testRes.ok ? "ok" : "fail"}">${testRes.ok ? "✓" : "✕"} ${escHtml(testRes.detail)}</div>` : ""}
            ${toolsHtml}
            <div class="mcp-card-foot">
              <span class="mcp-cfg-path" title="${escHtml(sv.config_path)}">${escHtml(sv.config_path)}</span>
              <div class="mcp-card-btns">
                <button class="btn-tiny" data-mcp-test="${escHtml(sv.name)}" data-mcp-src="${escHtml(sv.source_id)}">Test</button>
                ${syncLabel ? `<button class="btn-tiny" style="color:var(--cyan)" data-mcp-sync="${escHtml(sv.name)}" data-mcp-src="${escHtml(sv.source_id)}" data-mcp-dst="${escHtml(sv.can_sync_to)}" title="Copy & convert schema to ${escHtml(sv.can_sync_to)}">${syncLabel}</button>` : ""}
                ${!sv.readonly ? `<button class="btn-tiny" style="color:${sv.enabled ? "var(--gold)" : "var(--green)"}" data-mcp-toggle="${escHtml(sv.name)}" data-mcp-src="${escHtml(sv.source_id)}">${sv.enabled ? "Disable" : "Enable"}</button>` : ""}
                ${!sv.readonly ? `<button class="btn-tiny" style="color:var(--red)" data-mcp-del="${escHtml(sv.name)}" data-mcp-src="${escHtml(sv.source_id)}" title="Remove MCP server">✕</button>` : ""}
              </div>
            </div>
          </div>`;
      }).join("");

      viewer.innerHTML = `
        <div class="mcp-panel">
          <div class="mcp-toolbar">
            <div class="mcp-filters">
              ${[["all", "All"], ["agy", "AGY"], ["opencode", "OpenCode"], ["project", "Project"]].map(([k, lbl]) =>
                `<button class="mcp-filter-btn ${state.mcpFilter === k ? "active" : ""}" data-mcp-filter="${k}">${lbl}</button>`
              ).join("")}
            </div>
            <div class="mcp-actions-top">
              <button id="btn-mcp-scan" class="btn-mini" title="Rescan MCP configs & tool caches">↻ Scan</button>
              <button id="btn-mcp-add-toggle" class="btn-gold" style="height:21px;padding:0 9px;flex:none;font-size:10px">${state.mcpShowAdd ? "✕ Close" : "+ Add MCP"}</button>
            </div>
          </div>
          ${addCardHtml}
          ${cardsHtml || '<div class="diff-empty">No MCP servers configured for this filter. Click <b>+ Add MCP</b> to register one across Antigravity and OpenCode.</div>'}
          <div class="mcp-note">
            Unified config hub for <b>Antigravity</b> (<code>mcp_config.json</code>), <b>OpenCode</b> (<code>opencode.json</code>), and project <code>.mcp.json</code>. Click <b>↻ Restart</b> on an agent tab after adding or toggling servers so the harness reloads its tools.
          </div>
        </div>`;
      return;
    }

    if (state.povMode === "harness") {
      const h = state.harnessData;
      const lp = h?.loop || {};
      const br = h?.bridge || {};
      const wts = h?.worktrees || [];
      document.getElementById("pov-filename").textContent = "Meta-Harness Control";
      document.getElementById("pov-path").textContent = lp.running ? lp.phase : `Worktrees (${wts.length}) · Verify Loop · Structured API`;
      document.getElementById("pov-meta").textContent = lp.state ? lp.state.toUpperCase() : "IDLE";

      const agyBr = br.agy || {};
      const ocBr = br.opencode || {};
      const defaultCmd = state.harnessLoopCmd || lp.command || "pytest";

      const wtRows = wts.map((w) => {
        const boundHtml = (w.bound_agents || []).map((ag) => `<span class="tok-pill ${ag === "agy" ? "agy" : "opencode"}">${ag}</span>`).join("");
        const diffHtml = (w.ins || w.dels) ? `<span class="sc-diff"><span class="ins">+${w.ins}</span><span class="del">-${w.dels}</span></span>` : (w.changed ? `<span style="color:var(--gold);font-family:var(--font-mono);font-size:9.5px">${w.changed} mod</span>` : `<span style="color:var(--text-mute);font-size:9.5px">clean</span>`);
        return `
          <div class="wt-row ${w.bound_agents?.length ? "active-wt" : ""}">
            <div class="wt-top">
              <span class="wt-branch" title="${escHtml(w.path)}">${w.is_main ? "★ " : "⎇ "}${escHtml(w.branch)}</span>
              <div style="display:flex;align-items:center;gap:4px">${boundHtml}${diffHtml}</div>
            </div>
            <div class="wt-foot">
              <span class="mcp-cfg-path">${escHtml(w.is_main ? "Main workspace" : `.mc-worktrees/${w.name}`)}</span>
              <div class="mcp-card-btns">
                <button class="btn-tiny" data-wt-bind="agy" data-wt-path="${escHtml(w.path)}" title="Run Antigravity inside this worktree">Bind AGY</button>
                <button class="btn-tiny" data-wt-bind="opencode" data-wt-path="${escHtml(w.path)}" title="Run OpenCode inside this worktree">Bind OC</button>
                ${w.is_mc ? `<button class="btn-tiny" style="color:var(--green)" data-wt-merge="${escHtml(w.branch)}" title="Merge ${escHtml(w.branch)} into main">Merge</button>` : ""}
                ${w.is_mc ? `<button class="btn-tiny" style="color:var(--red)" data-wt-rm="${escHtml(w.path)}" title="Remove worktree & branch">✕</button>` : ""}
              </div>
            </div>
          </div>`;
      }).join("");

      const histHtml = (lp.history || []).map((it) => `
        <span class="loop-hist-chip ${it.rc === 0 ? "ok" : "fail"}" title="${escHtml(it.summary)}">
          #${it.attempt} ${it.rc === 0 ? "✓" : `rc=${it.rc}`}
        </span>`).join("");

      viewer.innerHTML = `
        <div class="harness-panel">
          <!-- 1. STRUCTURED HARNESS BRIDGE & DISPATCH -->
          <div class="harness-card">
            <div class="git-sec-hdr">
              <span>STRUCTURED HARNESS BRIDGE</span>
              <button id="btn-harness-refresh" class="btn-tiny">↻ Probe</button>
            </div>
            <div class="harness-bridge-grid">
              <div class="bridge-pill">
                <div class="bridge-pill-top">
                  <span>⚡ Antigravity</span>
                  <span class="tok-src-badge ${agyBr.connected ? "on" : ""}">${agyBr.connected ? "API" : "PTY"}</span>
                </div>
                <div class="bridge-pill-sub">${escHtml(agyBr.mode || "PTY Interactive")}</div>
              </div>
              <div class="bridge-pill">
                <div class="bridge-pill-top">
                  <span>◆ OpenCode</span>
                  <span class="tok-src-badge ${ocBr.connected ? "on" : ""}">${ocBr.connected ? "API" : "PTY"}</span>
                </div>
                <div class="bridge-pill-sub">${escHtml(ocBr.mode || "PTY Interactive")}</div>
              </div>
            </div>
            <textarea id="harness-dispatch-prompt" class="harness-textarea" placeholder="Dispatch structured task to Antigravity or OpenCode (uses API when connected, else PTY)…" spellcheck="false"></textarea>
            <div class="harness-row">
              <select id="harness-dispatch-agent">
                <option value="agy">⚡ Antigravity</option>
                <option value="opencode">◆ OpenCode</option>
                ${state.customAgents.map((a) => `<option value="${escHtml(a.id)}">◈ ${escHtml(a.label)}</option>`).join("")}
              </select>
              <label style="display:flex;align-items:center;gap:4px;font-size:10px;color:var(--text-dim)" title="Use structured API when connected">
                <input id="harness-prefer-api" type="checkbox" checked style="width:auto;height:auto" /> API
              </label>
              <label style="display:flex;align-items:center;gap:4px;font-size:10px;color:var(--purple);flex:1" title="Auto-compile & prepend project memory context before sending">
                <input id="harness-use-persyst" type="checkbox" checked style="width:auto;height:auto" /> +Memory
              </label>
              <button id="btn-harness-dispatch" class="btn-gold" style="flex:none;padding:0 12px;height:25px">Dispatch ↗</button>
            </div>
          </div>

          <!-- 2. AUTOMATED VERIFY-AND-RETRY LOOP + TOKEN BUDGET -->
          <div class="harness-card ${escHtml(lp.state || "")}">
            <div class="git-sec-hdr">
              <span>VERIFY-AND-RETRY LOOP</span>
              <span class="loop-status-pill ${escHtml(lp.state || "")}">${escHtml(lp.state || "idle")}</span>
            </div>
            <div class="harness-row">
              <input id="loop-cmd" type="text" value="${escHtml(defaultCmd)}" placeholder="Verify command (e.g. pytest / npm test)" style="flex:1" spellcheck="false" />
            </div>
            <div class="harness-row">
              <select id="loop-agent" style="flex:1">
                <option value="agy" ${lp.agent === "agy" ? "selected" : ""}>Fix w/ Antigravity</option>
                <option value="opencode" ${lp.agent === "opencode" ? "selected" : ""}>Fix w/ OpenCode</option>
              </select>
              <input id="loop-retries" type="number" min="1" max="10" value="${lp.max_retries || 3}" title="Max retry attempts" style="width:52px" />
              <input id="loop-budget" type="number" min="0" step="100" value="${lp.token_budget ? Math.round(lp.token_budget / 1000) : 0}" placeholder="Cap K" title="Optional token budget cap in K (0 = unlimited)" style="width:68px" />
              ${lp.running
                ? `<button id="btn-loop-stop" class="btn-mini" style="color:var(--red);border-color:var(--red)">■ Stop</button>`
                : `<button id="btn-loop-start" class="btn-gold" style="flex:none;padding:0 10px;height:25px">▶ Start</button>`}
            </div>
            <div style="display:flex;justify-content:space-between;font-family:var(--font-mono);font-size:10px;color:var(--text-dim)">
              <span>${escHtml(lp.phase || "Idle — runs verify cmd and feeds failures back to agent until green")}</span>
              ${lp.tokens_used ? `<span style="color:var(--gold)">+${fmtTokens(lp.tokens_used)} tok</span>` : ""}
            </div>
            ${histHtml ? `<div class="loop-hist">${histHtml}</div>` : ""}
            ${lp.last_output ? `<div class="loop-output">${escHtml(lp.last_output)}</div>` : ""}
          </div>

          <!-- 3. GIT WORKTREE ISOLATION -->
          <div class="harness-card">
            <div class="git-sec-hdr">
              <span>GIT WORKTREE ISOLATION (PARALLEL AGENTS)</span>
            </div>
            ${h?.in_git ? `
            <div class="harness-row">
              <select id="wt-agent">
                <option value="opencode">◆ OpenCode</option>
                <option value="agy">⚡ Antigravity</option>
              </select>
              <input id="wt-slug" type="text" placeholder="task slug (e.g. auth-fix)" style="flex:1" spellcheck="false" />
              <button id="btn-wt-create" class="btn-gold" style="flex:none;padding:0 10px;height:25px">+ Isolate</button>
            </div>
            <div class="stat-list">${wtRows || '<div style="color:var(--text-mute);font-size:10.5px">No worktrees yet.</div>'}</div>`
            : `<div style="color:var(--text-mute);font-size:10.5px">Initialize Git in this workspace to enable worktree isolation.</div>`}
          </div>
        </div>`;
      return;
    }

    if (state.povMode === "persyst") {
      const ps = state.persystData;
      const st = ps?.status || {};
      const wired = ps?.mcp_wired || {};
      const rulesInfo = ps?.rules || {};
      const list = state.persystSearchResults !== null ? state.persystSearchResults : (ps?.memories || []);
      document.getElementById("pov-filename").textContent = "Project Memory";
      document.getElementById("pov-path").textContent = st.installed ? `Workspace · ${st.workspace_id} (${st.db_size_kb || 0} KB)` : "Memory engine not detected";
      document.getElementById("pov-meta").textContent = `${list.length} ${state.persystSearchResults !== null ? "hits" : "memories"}`;

      if (!ps) {
        viewer.innerHTML = `<div class="diff-empty">${state.persystError ? `Memory bridge error: ${escHtml(state.persystError)} ` : "Connecting to project memory bridge…"} <button data-ps-reconnect="1" class="btn-mini" style="margin-left:6px">↻ Reconnect</button></div>`;
        return;
      }
      if (!st.installed) {
        viewer.innerHTML = `<div class="diff-empty">Memory backend (Persyst / ScopeKeep) was not found at <code>~/persyst/index.js</code> or in <code>PATH</code>.</div>`;
        return;
      }

      const pinnedRoot = wired.pinned_root || "";
      const pinnedSrcs = (wired.pinned_sources || []).join(", ");
      const needWire = !wired.agy || !wired.opencode || Boolean(pinnedRoot);
      const needRules = !rulesInfo.found;
      const ctxPack = state.persystContextPack;
      const cons = state.persystConsolidation;
      const stats = ps.stats || [];
      const errMsg = ps.error || state.persystError || (!st.running && st.last_error ? st.last_error : "");
      const latTxt = st.running && st.last_latency_ms ? ` · ${st.last_latency_ms}ms` : "";
      const healthLbl = state.persystLoading ? "Waking…" : (errMsg ? "Error" : (st.running ? `Live${latTxt}` : "Standby"));
      const healthDot = errMsg ? "err" : (st.running ? "ok" : "warn");

      const memCards = list.map((m) => {
        const cat = parseMemoryCategory(m.content);
        const catCls = cat.toLowerCase();
        const imp = m.importance_score != null ? `imp ${Number(m.importance_score).toFixed(2)}` : "";
        const sim = m.similarity != null ? ` · ${(Number(m.similarity) * 100).toFixed(0)}% match` : "";
        return `
          <div class="ps-mem-card">
            <div class="ps-mem-top">
              <span class="ps-cat ${escHtml(catCls)}">${escHtml(cat)} #${m.id ?? "?"}</span>
              <span class="ps-mem-meta">${escHtml(imp)}${escHtml(sim)} ${m.created_at ? "· " + fmtAgo(m.created_at) : ""}</span>
            </div>
            <div class="ps-mem-content">${escHtml(m.content || m.summary || "")}</div>
            <div class="ps-mem-foot">
              <span class="ps-mem-meta">${escHtml(m.agent_id || m.namespace || "shared")}</span>
              <div class="mcp-card-btns">
                <button class="btn-tiny" style="color:var(--gold)" data-ps-inject="agy" data-ps-text="${escHtml(m.content || "")}" title="Inject memory into Antigravity">→ AGY</button>
                <button class="btn-tiny" style="color:var(--purple)" data-ps-inject="opencode" data-ps-text="${escHtml(m.content || "")}" title="Inject memory into OpenCode">→ OC</button>
                ${m.id != null ? `<button class="btn-tiny" style="color:var(--red)" data-ps-del="${m.id}" title="Delete memory #${m.id}">✕</button>` : ""}
              </div>
            </div>
          </div>`;
      }).join("");

      const statsHtml = stats.length ? `
        <div>
          <div class="git-sec-hdr"><span>AGENT MEMORY REPUTATION</span></div>
          <div class="stat-list">
            ${stats.map((a) => `
              <div class="tok-sess-row">
                <span style="color:var(--cyan);font-weight:700">${escHtml(a.agent_id || "agent")}</span>
                <span style="color:var(--text-dim)">${a.memories_created || 0} saved · rep <b style="color:var(--green)">${Number(a.reputation_score ?? 1).toFixed(2)}</b></span>
              </div>`).join("")}
          </div>
        </div>` : "";

      viewer.innerHTML = `
        <div class="persyst-panel">
          <!-- STATUS & ONE-CLICK WORKSPACE OPS -->
          <div class="ps-status-bar">
            <div class="ps-status-left">
              <span class="mcp-dot ${healthDot}"></span>
              <span class="ps-ws-id" title="${escHtml(st.workspace_root || "")}">${escHtml(st.workspace_id)}</span>
              <span class="mcp-badge">${escHtml(healthLbl)}</span>
              <span class="mcp-badge ${wired.agy ? "agy" : ""}">AGY ${wired.agy ? "✓" : "—"}</span>
              <span class="mcp-badge ${wired.opencode ? "opencode" : ""}">OC ${wired.opencode ? "✓" : "—"}</span>
              <span class="mcp-badge ${rulesInfo.found ? "agy" : ""}" title="${escHtml(rulesInfo.file || "No .agents/AGENTS.md Persyst block")}">Rules ${rulesInfo.found ? "✓" : "—"}</span>
            </div>
            <div class="ps-actions-row">
              ${(needWire || needRules) ? `<button data-ps-init="1" class="btn-tiny" style="color:${pinnedRoot ? "var(--amber)" : "var(--green)"};border-color:${pinnedRoot ? "rgba(245,158,11,0.5)" : "rgba(74,222,128,0.45)"}" title="Configure dynamic MCP + .agents/AGENTS.md Active Context for this workspace">${pinnedRoot ? "⚡ Unpin & Init" : "⚡ Init Native"}</button>` : ""}
              ${needWire ? `<button id="btn-ps-wire" class="btn-tiny" title="Register dynamic workspace-scoped memory MCP in Antigravity & OpenCode">Wire MCP</button>` : ""}
              <button data-ps-reconnect="1" class="btn-tiny" title="Restart & verify memory MCP bridge">↻ Reconnect</button>
              <button id="btn-ps-ingest" class="btn-tiny" title="Ingest recent git commits into project memory">↻ Ingest Git</button>
              <button id="btn-ps-watch" class="btn-tiny" title="Watch git repo every 5 min">◎ Watch</button>
              <button id="btn-ps-consolidate" class="btn-tiny" title="Review similar memories (non-destructive)">◈ Consolidate</button>
            </div>
          </div>
          ${pinnedRoot ? `<div class="mcp-test-msg fail" style="display:flex;align-items:center;justify-content:space-between;gap:8px;color:var(--amber);background:rgba(245,158,11,0.12)"><span>⚠ Global ScopeKeep config (${escHtml(pinnedSrcs || "MCP")}) is pinned to <code>${escHtml(pinnedRoot)}</code>, so agent memories won't save to this workspace.</span><button data-ps-wire="1" class="btn-tiny" style="color:var(--amber)">Unpin</button></div>` : ""}
          ${errMsg ? `<div class="mcp-test-msg fail" style="display:flex;align-items:center;justify-content:space-between;gap:8px"><span>✕ ${escHtml(errMsg)}</span><button data-ps-reconnect="1" class="btn-tiny">↻ Retry</button></div>` : ""}
          ${state.persystLoading && !list.length ? `<div class="diff-empty" style="padding:10px">Waking ScopeKeep memory bridge…</div>` : ""}

          <!-- TOKEN SAVINGS & ROI TELEMETRY -->
          ${renderPersystRoiCard(ps.roi || state.persystRoi, false)}

          <!-- CONTEXT PACK COMPILER (TOKEN-BUDGETED GRAPH RECALL) -->
          <div class="harness-card">
            <div class="git-sec-hdr"><span>OPTIMIZED CONTEXT PACK (GRAPH + DECAY)</span></div>
            <div class="harness-row">
              <input id="ps-ctx-query" type="text" placeholder="Task query (e.g. auth flow, styling rules)…" style="flex:1" spellcheck="false" />
              <input id="ps-ctx-budget" type="number" min="500" max="8000" step="500" value="2500" title="Max tokens budget" style="width:66px" />
              <button id="btn-ps-ctx" class="btn-gold" style="flex:none;padding:0 10px;height:25px">Compile</button>
            </div>
            ${ctxPack ? `
            <div class="ps-ctx-box">${escHtml(ctxPack.context || JSON.stringify(ctxPack, null, 2))}</div>
            <div class="harness-row" style="justify-content:flex-end">
              <button id="btn-ps-ctx-copy" class="btn-tiny">Copy</button>
              <button id="btn-ps-ctx-agy" class="btn-tiny" style="color:var(--gold)">⚡ Inject AGY</button>
              <button id="btn-ps-ctx-oc" class="btn-tiny" style="color:var(--purple)">◆ Inject OC</button>
            </div>` : ""}
          </div>

          ${cons ? `
          <div class="harness-card">
            <div class="git-sec-hdr"><span>CONSOLIDATION PROPOSALS</span><button id="btn-ps-cons-close" class="btn-tiny">✕</button></div>
            <div class="ps-ctx-box">${escHtml(typeof cons === "string" ? cons : JSON.stringify(cons, null, 2))}</div>
          </div>` : ""}

          <!-- QUICK SAVE MEMORY -->
          <div class="harness-card">
            <div class="git-sec-hdr"><span>SAVE DURABLE MEMORY</span></div>
            <div class="harness-row">
              <select id="ps-add-prefix">
                <option value="Decision:">Decision</option>
                <option value="Rule:">Rule</option>
                <option value="Config:">Config</option>
                <option value="Architecture:">Arch</option>
                <option value="Stack:">Stack</option>
                <option value="Preference:">Pref</option>
                <option value="Note:">Note</option>
              </select>
              <input id="ps-add-text" type="text" placeholder="One concise self-contained fact…" style="flex:1" spellcheck="false" />
              <button id="btn-ps-add" class="btn-gold" style="flex:none;padding:0 10px;height:25px">Save</button>
            </div>
          </div>

          <!-- HYBRID RRF SEARCH + MEMORY LIST -->
          <div>
            <div class="git-sec-hdr">
              <span>${state.persystSearchResults !== null ? "SEARCH RESULTS" : (state.persystSort === "important" ? "MOST IMPORTANT MEMORIES" : "RECENT MEMORIES")}</span>
              <div style="display:flex;gap:3px">
                <button class="btn-tiny ${state.persystSort === "recent" && state.persystSearchResults === null ? "active" : ""}" data-ps-sort="recent">Recent</button>
                <button class="btn-tiny ${state.persystSort === "important" && state.persystSearchResults === null ? "active" : ""}" data-ps-sort="important">Important</button>
              </div>
            </div>
            <div class="harness-row" style="margin-bottom:6px">
              <input id="ps-search-q" type="text" value="${escHtml(state.persystSearchQuery)}" placeholder="Search project memory (RRF hybrid)…" style="flex:1" spellcheck="false" />
              <select id="ps-search-mode">
                <option value="rrf" ${state.persystSearchMode === "rrf" ? "selected" : ""}>RRF</option>
                <option value="hybrid" ${state.persystSearchMode === "hybrid" ? "selected" : ""}>Hybrid</option>
                <option value="bm25" ${state.persystSearchMode === "bm25" ? "selected" : ""}>BM25</option>
                <option value="vector" ${state.persystSearchMode === "vector" ? "selected" : ""}>Vector</option>
              </select>
              <button id="btn-ps-search" class="btn-mini">Search</button>
              ${state.persystSearchResults !== null ? `<button id="btn-ps-clear" class="btn-mini">✕</button>` : ""}
            </div>
            <div class="stat-list">
              ${memCards || '<div class="diff-empty">No memories stored for this workspace yet. Click <b>↻ Ingest Git</b> or save a Decision/Rule above!</div>'}
            </div>
          </div>

          ${statsHtml}
        </div>`;
      return;
    }

    renderPovTabs();
    const f = state.fileCache;
    if (!f) {
      viewer.innerHTML = `<div class="diff-empty">Waiting for agent file activity — click any file in Explorer, Search, or Code Map.</div>`;
      return;
    }

    document.getElementById("pov-filename").textContent = f.name;
    renderBreadcrumb(f.path);
    const badge = f.status ? `[${f.status === "??" ? "NEW" : f.status}] ` : "";
    document.getElementById("pov-meta").textContent = `${badge}${fmtAgo(f.mtime)}`;

    const fileMemBanner = (state.fileMemHistory && state.fileMemHistory.path === f.path) ? (() => {
      const res = state.fileMemHistory.result || {};
      const items = res.memories || res.history || res.results || [];
      const body = items.length
        ? items.slice(0, 6).map((it) => `<div class="file-mem-item">${escHtml(it.content || it.summary || JSON.stringify(it))}</div>`).join("")
        : `<div class="file-mem-item" style="color:var(--text-mute)">${escHtml(res.text || res.message || "No project memories linked to this file yet.")}</div>`;
      return `
        <div class="file-mem-banner">
          <div class="file-mem-hdr">
            <span>File Memory (${items.length})</span>
            <button id="btn-close-file-mem" class="btn-tiny">✕</button>
          </div>
          ${body}
        </div>`;
    })() : "";

    if (state.povMode === "diff") {
      if (!f.diff || !f.diff.trim()) {
        viewer.innerHTML = `${fileMemBanner}<div class="diff-empty">No unstaged/staged git diff for <b>${escHtml(f.path)}</b>.</div>`;
        return;
      }
      viewer.innerHTML = fileMemBanner + renderDiffHtml(f.diff);
      return;
    }

    // Live Agent Writing Cursor + IDE Git Gutter Markers (+, ~, -)
    const { added, modified, deleted, written, lastWritten } = parseDiffWrittenLines(f.diff);
    const isFreshEdit = (Date.now() - state.lastFreshEditAt) < 12000;
    const isRecentlyModified = f.mtime && (Date.now() / 1000 - f.mtime) < 120;
    const curSess = state.sessions.find((s) => s.id === state.activeSessionId);
    const agyWorking = curSess?.agents?.agy === "working";
    const ocWorking = curSess?.agents?.opencode === "working";
    const writerKey = ocWorking && !agyWorking ? "opencode" : (agyWorking ? "agy" : (state.activeAgent === "opencode" ? "opencode" : "agy"));
    const writerName = writerKey === "opencode" ? "OpenCode" : "Antigravity";
    const showCursor = lastWritten && (agyWorking || ocWorking || isRecentlyModified);

    const lines = f.content.split("\n").slice(0, 700);
    viewer.innerHTML = fileMemBanner + lines.map((l, i) => {
      const ln = i + 1;
      const isCursor = showCursor && ln === lastWritten;
      const isWritten = written.has(ln);
      const gCls = modified.has(ln) ? "mod" : (added.has(ln) ? "add" : (deleted.has(ln) ? "del" : ""));
      const cls = [
        state.highlightLine === ln ? "hl-line" : "",
        isCursor ? "ai-cursor-line" : (isWritten ? `ai-written ${isFreshEdit ? "fresh" : ""}` : ""),
      ].filter(Boolean).join(" ");
      const cursorMarkup = isCursor
        ? `<span class="ai-caret"></span><span class="ai-cursor-pill ${writerKey}">${writerName}</span>`
        : "";
      return `<div class="code-line ${cls}" data-ln="${ln}"><span class="code-ln">${ln}</span><span class="code-gutter ${gCls}"></span><span class="code-txt">${highlightLine(l, f.ext)}${cursorMarkup}</span></div>`;
    }).join("");
  }

  document.getElementById("pov-viewer").addEventListener("click", async (ev) => {
    if (ev.target.id === "btn-back-git") {
      state.commitPreview = null;
      renderPov();
      document.getElementById("pov-viewer").scrollTop = 0;
      return;
    }
    const gitOpen = ev.target.closest("[data-git-open]");
    if (gitOpen) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      setPovMode("diff");
      openFileInPov(gitOpen.dataset.gitOpen);
      return;
    }
    const statFile = ev.target.closest("[data-stat-file]");
    if (statFile) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      setPovMode("code");
      openFileInPov(statFile.dataset.statFile);
      return;
    }
    const actBtn = ev.target.closest("[data-git-act]");
    if (actBtn) {
      const act = actBtn.dataset.gitAct;
      const path = actBtn.dataset.gitPath || "";
      if (act === "discard") {
        const label = path || "all unstaged changes";
        if (!confirm(`Discard changes to ${label}?\n\nThis cannot be undone.`)) return;
      }
      const res = await apiAction(
        `/api/git/action?session=${state.activeSessionId}`,
        { action: act, path },
        "Git action failed"
      );
      if (res.ok) {
        await Promise.all([refreshGitPanel(), refreshTree(), refreshSessions(), refreshEvents()]);
      }
      return;
    }
    if (ev.target.id === "btn-git-new-branch") {
      const br = prompt("New branch name (e.g. feat/auth):");
      if (!br || !br.trim()) return;
      const res = await apiAction(`/api/git/action?session=${state.activeSessionId}`, { action: "new_branch", branch: br.trim() }, "Branch create failed");
      if (res.ok) {
        toast(`Switched to new branch ${br.trim()}`, "ok");
        await Promise.all([refreshGitPanel(), refreshSessions(), refreshEvents()]);
      }
      return;
    }
    if (ev.target.id === "btn-git-commit") {
      const inp = document.getElementById("git-commit-msg");
      const msg = inp ? inp.value.trim() : "";
      if (!msg) return;
      const res = await apiAction(
        `/api/git/action?session=${state.activeSessionId}`,
        { action: "commit", message: msg },
        "Commit failed"
      );
      if (res.ok) {
        state.gitMsgDraft = "";
        await Promise.all([refreshGitPanel(), refreshTree(), refreshSessions(), refreshEvents()]);
      } else if (inp) {
        inp.style.borderColor = "var(--red)";
      }
      return;
    }
    const commitRow = ev.target.closest("[data-commit-hash]");
    if (commitRow) {
      const data = await apiGet(`/api/git/show?session=${state.activeSessionId}&hash=${commitRow.dataset.commitHash}`);
      state.commitPreview = data;
      renderPov();
      document.getElementById("pov-viewer").scrollTop = 0;
      return;
    }

    // ── MCP HUB INTERACTIONS ──
    const mcpFilterBtn = ev.target.closest("[data-mcp-filter]");
    if (mcpFilterBtn) {
      state.mcpFilter = mcpFilterBtn.dataset.mcpFilter;
      saveUiState(false);
      renderPov();
      return;
    }
    if (ev.target.id === "btn-mcp-scan") {
      await refreshMcp();
      return;
    }
    if (ev.target.id === "btn-mcp-add-toggle" || ev.target.id === "btn-mcp-cancel") {
      state.mcpShowAdd = ev.target.id === "btn-mcp-add-toggle" ? !state.mcpShowAdd : false;
      state.mcpForm.error = "";
      renderPov();
      return;
    }
    const presetBtn = ev.target.closest("[data-mcp-preset]");
    if (presetBtn) {
      const p = MCP_PRESETS[Number(presetBtn.dataset.mcpPreset)];
      if (p) {
        state.mcpForm = { ...state.mcpForm, name: p.name, transport: p.transport, command: p.command, args: p.args, url: p.url, error: "" };
        renderPov();
      }
      return;
    }
    if (ev.target.id === "btn-mcp-save") {
      const nameEl = document.getElementById("mcp-in-name");
      const tgtEl = document.getElementById("mcp-in-target");
      const trEl = document.getElementById("mcp-in-transport");
      const cmdEl = document.getElementById("mcp-in-cmd");
      const argsEl = document.getElementById("mcp-in-args");
      const urlEl = document.getElementById("mcp-in-url");
      const envEl = document.getElementById("mcp-in-env");
      const envRaw = envEl ? envEl.value : "";
      const envObj = {};
      for (const line of envRaw.split("\n")) {
        const idx = line.indexOf("=");
        if (idx > 0) {
          const k = line.slice(0, idx).trim();
          const v = line.slice(idx + 1).trim();
          if (k) envObj[k] = v;
        }
      }
      const payload = {
        name: nameEl ? nameEl.value.trim() : "",
        target: tgtEl ? tgtEl.value : "both",
        transport: trEl ? trEl.value : "stdio",
        command: cmdEl ? cmdEl.value.trim() : "",
        args: argsEl ? argsEl.value.trim() : "",
        url: urlEl ? urlEl.value.trim() : "",
        env: envObj,
      };
      state.mcpForm = { ...payload, env: envRaw, error: "" };
      const res = await apiAction(
        `/api/mcp/add?session=${state.activeSessionId}`,
        payload,
        "Failed to save MCP server"
      );
      if (res.ok) {
        state.mcpShowAdd = false;
        state.mcpForm = { name: "", target: "both", transport: "stdio", command: "", args: "", url: "", env: "", error: "" };
        await Promise.all([refreshMcp(), refreshEvents()]);
      } else {
        state.mcpForm.error = res.error || "Failed to save MCP server";
        renderPov();
      }
      return;
    }
    const toolsBtn = ev.target.closest("[data-mcp-tools]");
    if (toolsBtn) {
      const k = toolsBtn.dataset.mcpTools;
      if (state.mcpExpandedTools.has(k)) state.mcpExpandedTools.delete(k);
      else state.mcpExpandedTools.add(k);
      renderPov();
      return;
    }
    const testBtn = ev.target.closest("[data-mcp-test]");
    if (testBtn) {
      const name = testBtn.dataset.mcpTest, src = testBtn.dataset.mcpSrc;
      const res = await apiAction(
        `/api/mcp/test?session=${state.activeSessionId}`,
        { name, source_id: src },
        "MCP test failed"
      );
      state.mcpTestResults[`${src}:${name}`] = res;
      renderPov();
      return;
    }
    const togBtn = ev.target.closest("[data-mcp-toggle]");
    if (togBtn) {
      const res = await apiAction(
        `/api/mcp/toggle?session=${state.activeSessionId}`,
        { name: togBtn.dataset.mcpToggle, source_id: togBtn.dataset.mcpSrc },
        "MCP toggle failed"
      );
      if (res.ok) await Promise.all([refreshMcp(), refreshEvents()]);
      return;
    }
    const syncBtn = ev.target.closest("[data-mcp-sync]");
    if (syncBtn) {
      const res = await apiAction(
        `/api/mcp/sync?session=${state.activeSessionId}`,
        {
          name: syncBtn.dataset.mcpSync,
          from_source: syncBtn.dataset.mcpSrc,
          to_target: syncBtn.dataset.mcpDst,
        },
        "MCP sync failed"
      );
      if (res.ok) await Promise.all([refreshMcp(), refreshEvents()]);
      return;
    }
    const delBtn = ev.target.closest("[data-mcp-del]");
    if (delBtn) {
      const name = delBtn.dataset.mcpDel;
      if (!confirm(`Remove MCP server "${name}" from its config?\n\nA .mc.bak backup is kept next to the config file.`)) return;
      const res = await apiAction(
        `/api/mcp/delete?session=${state.activeSessionId}`,
        { name, source_id: delBtn.dataset.mcpSrc },
        "MCP delete failed"
      );
      if (res.ok) await Promise.all([refreshMcp(), refreshEvents()]);
      return;
    }

    // ── META-HARNESS INTERACTIONS ──
    if (ev.target.id === "btn-harness-refresh") {
      await refreshHarness();
      return;
    }
    if (ev.target.id === "btn-harness-dispatch") {
      const prEl = document.getElementById("harness-dispatch-prompt");
      const agEl = document.getElementById("harness-dispatch-agent");
      const apiEl = document.getElementById("harness-prefer-api");
      const psEl = document.getElementById("harness-use-persyst");
      const prompt = prEl ? prEl.value.trim() : "";
      const agent = agEl ? agEl.value : "agy";
      if (!prompt) { toast("Enter a task prompt to dispatch"); return; }
      const res = await apiAction(`/api/harness/dispatch?session=${state.activeSessionId}`, {
        agent, prompt,
        prefer_api: apiEl ? apiEl.checked : true,
        use_persyst: psEl ? psEl.checked : true,
      }, "Dispatch failed");
      if (res.ok) {
        if (prEl) prEl.value = "";
        const extra = res.persyst_injected ? ` (+${res.persyst_injected} memories)` : "";
        toast(`Dispatched to ${agent.toUpperCase()} via ${res.via}${extra}`, "ok");
        await Promise.all([refreshHarness(), refreshEvents()]);
      }
      return;
    }
    if (ev.target.id === "btn-loop-start") {
      const cmd = (document.getElementById("loop-cmd")?.value || "").trim();
      const agent = document.getElementById("loop-agent")?.value || "agy";
      const retries = Number(document.getElementById("loop-retries")?.value || 3);
      const budgetK = Number(document.getElementById("loop-budget")?.value || 0);
      if (!cmd) { toast("Enter a verify command (e.g. pytest)"); return; }
      state.harnessLoopCmd = cmd;
      const res = await apiAction(`/api/harness/loop/start?session=${state.activeSessionId}`, {
        agent, command: cmd, max_retries: retries, token_budget: budgetK > 0 ? budgetK * 1000 : 0,
      }, "Failed to start verify loop");
      if (res.ok) await Promise.all([refreshHarness(), refreshEvents()]);
      return;
    }
    if (ev.target.id === "btn-loop-stop") {
      await apiAction(`/api/harness/loop/stop?session=${state.activeSessionId}`, {}, "Failed to stop loop");
      await Promise.all([refreshHarness(), refreshEvents()]);
      return;
    }
    if (ev.target.id === "btn-wt-create") {
      const agent = document.getElementById("wt-agent")?.value || "opencode";
      const slug = (document.getElementById("wt-slug")?.value || "").trim();
      const res = await apiAction(`/api/worktrees/create?session=${state.activeSessionId}`, { agent, slug }, "Worktree creation failed");
      if (res.ok) {
        toast(`Isolated ${agent.toUpperCase()} in ${res.worktree.branch}`, "ok");
        await Promise.all([refreshHarness(), refreshSessions(), refreshEvents()]);
      }
      return;
    }
    const wtBind = ev.target.closest("[data-wt-bind]");
    if (wtBind) {
      const res = await apiAction(`/api/worktrees/bind?session=${state.activeSessionId}`, {
        agent: wtBind.dataset.wtBind, path: wtBind.dataset.wtPath,
      }, "Bind failed");
      if (res.ok) {
        toast(`Bound ${wtBind.dataset.wtBind.toUpperCase()} to worktree`, "ok");
        await Promise.all([refreshHarness(), refreshEvents()]);
      }
      return;
    }
    const wtMerge = ev.target.closest("[data-wt-merge]");
    if (wtMerge) {
      if (!confirm(`Merge worktree branch "${wtMerge.dataset.wtMerge}" into current main branch?`)) return;
      const res = await apiAction(`/api/worktrees/merge?session=${state.activeSessionId}`, { branch: wtMerge.dataset.wtMerge }, "Merge failed");
      if (res.ok) {
        toast(`Merged ${wtMerge.dataset.wtMerge}`, "ok");
        await Promise.all([refreshHarness(), refreshTree(), refreshSessions(), refreshEvents()]);
      }
      return;
    }
    const wtRm = ev.target.closest("[data-wt-rm]");
    if (wtRm) {
      if (!confirm("Remove this worktree and delete its mc/* branch?")) return;
      const res = await apiAction(`/api/worktrees/remove?session=${state.activeSessionId}`, { path: wtRm.dataset.wtRm }, "Worktree remove failed");
      if (res.ok) await Promise.all([refreshHarness(), refreshSessions(), refreshEvents()]);
      return;
    }

    // ── PERSYST / SCOPEKEEP INTERACTIONS ──
    if (ev.target.closest("[data-ps-reconnect]")) {
      state.persystLoading = true;
      state.persystError = "";
      renderPov();
      const res = await apiAction(`/api/persyst/reconnect?session=${state.activeSessionId}`, {}, "Memory reconnect failed");
      if (res.ok) {
        toast("Memory bridge reconnected", "ok");
        await Promise.all([refreshPersyst(true), refreshEvents()]);
      } else {
        state.persystLoading = false;
        state.persystError = res.error || "Reconnect failed";
        renderPov();
      }
      return;
    }
    if (ev.target.id === "btn-close-file-mem") {
      state.fileMemHistory = null;
      renderPov();
      return;
    }
    if (ev.target.id === "btn-ps-wire" || ev.target.closest("[data-ps-wire]")) {
      const res = await apiAction(`/api/persyst/wire-mcp?session=${state.activeSessionId}`, { target: "both" }, "Failed to wire memory MCP");
      if (res.ok) {
        toast(`Wired Memory MCP → ${(res.written || []).join(", ")}`, "ok");
        await Promise.all([refreshPersyst(true), refreshMcp(), refreshEvents()]);
      }
      return;
    }
    if (ev.target.closest("[data-ps-init]")) {
      toast("Initializing native Persyst rules & active context…", "ok");
      const res = await apiAction(`/api/persyst/init-workspace?session=${state.activeSessionId}`, {}, "Native Persyst init failed");
      if (res.ok) {
        if (res.optimization?.after) state.persystRoi = res.optimization.after;
        toast(`Persyst configured (${res.rules?.file || ".agents/AGENTS.md"})`, "ok");
        await Promise.all([refreshPersyst(true), refreshMcp(), refreshTree(), refreshEvents()]);
      }
      return;
    }
    if (ev.target.id === "btn-ps-ingest") {
      toast("Ingesting recent git commits into memory…", "ok");
      const res = await apiAction(`/api/persyst/ingest?session=${state.activeSessionId}`, { count: 20 }, "Git ingest failed");
      if (res.ok) {
        toast("Ingested git commits into memory", "ok");
        await Promise.all([refreshPersyst(true), refreshEvents()]);
      }
      return;
    }
    if (ev.target.id === "btn-ps-watch") {
      const res = await apiAction(`/api/persyst/watch?session=${state.activeSessionId}`, {}, "Watch repo failed");
      if (res.ok) {
        toast("Memory engine is watching this git repository", "ok");
        refreshEvents();
      }
      return;
    }
    if (ev.target.id === "btn-ps-consolidate") {
      const res = await apiAction(`/api/persyst/consolidate?session=${state.activeSessionId}`, {}, "Consolidation failed");
      if (res.ok) {
        state.persystConsolidation = res.result;
        renderPov();
      }
      return;
    }
    if (ev.target.id === "btn-ps-optimize") {
      toast("Optimizing Persyst summaries & rules…");
      const res = await apiAction(`/api/persyst/optimize?session=${state.activeSessionId}`, {}, "Optimization failed");
      if (res.ok && res.result) {
        if (res.result.after) state.persystRoi = res.result.after;
        const rSaved = res.result.rules_tokens_saved_per_turn || 0;
        const sUpd = res.result.summaries_updated || 0;
        toast(`Optimized: ${sUpd} summaries compressed, -${rSaved} tok/turn in rules`, "ok");
        refreshPersyst(true);
        if (state.povMode === "tokens") renderPov();
      }
      return;
    }
    if (ev.target.id === "btn-tok-open-mem") {
      setPovMode("persyst");
      return;
    }
    if (ev.target.id === "btn-ps-cons-close") {
      state.persystConsolidation = null;
      renderPov();
      return;
    }
    if (ev.target.id === "btn-ps-ctx") {
      const q = (document.getElementById("ps-ctx-query")?.value || "").trim();
      const budget = Number(document.getElementById("ps-ctx-budget")?.value || 2500);
      if (!q) { toast("Enter a query to compile context"); return; }
      const res = await apiAction(`/api/persyst/context?session=${state.activeSessionId}`, { query: q, max_tokens: budget }, "Context compile failed");
      if (res.ok) {
        state.persystContextPack = res.result;
        renderPov();
      }
      return;
    }
    if (ev.target.id === "btn-ps-ctx-copy" && state.persystContextPack?.context) {
      if (navigator.clipboard) navigator.clipboard.writeText(state.persystContextPack.context).catch(() => {});
      toast("Copied context pack", "ok");
      return;
    }
    if ((ev.target.id === "btn-ps-ctx-agy" || ev.target.id === "btn-ps-ctx-oc") && state.persystContextPack?.context) {
      const targetAg = ev.target.id === "btn-ps-ctx-agy" ? "agy" : "opencode";
      switchAgent(targetAg);
      await apiAction(`/api/send-input?session=${state.activeSessionId}`, {
        agent: targetAg,
        text: state.persystContextPack.context + "\r",
      }, "Could not inject context");
      toast(`Injected context pack into ${targetAg.toUpperCase()}`, "ok");
      refreshEvents();
      return;
    }
    if (ev.target.id === "btn-ps-add") {
      const pfx = document.getElementById("ps-add-prefix")?.value || "Note:";
      const txtEl = document.getElementById("ps-add-text");
      const raw = (txtEl?.value || "").trim();
      if (!raw) { toast("Enter a memory to save"); return; }
      const content = /^(Decision|Rule|Config|Architecture|Stack|Preference|Note):/i.test(raw) ? raw : `${pfx} ${raw}`;
      const res = await apiAction(`/api/persyst/add?session=${state.activeSessionId}`, { content, importance: 0.9 }, "Failed to save memory");
      if (res.ok) {
        if (txtEl) txtEl.value = "";
        state.persystSearchResults = null;
        toast("Saved to project memory", "ok");
        await Promise.all([refreshPersyst(true), refreshEvents()]);
      }
      return;
    }
    const sortBtn = ev.target.closest("[data-ps-sort]");
    if (sortBtn) {
      state.persystSort = sortBtn.dataset.psSort;
      state.persystSearchResults = null;
      saveUiState(false);
      await refreshPersyst(true);
      return;
    }
    if (ev.target.id === "btn-ps-search") {
      const q = (document.getElementById("ps-search-q")?.value || "").trim();
      const mode = document.getElementById("ps-search-mode")?.value || "rrf";
      state.persystSearchQuery = q;
      state.persystSearchMode = mode;
      if (!q) { state.persystSearchResults = null; renderPov(); return; }
      try {
        const res = await apiGet(`/api/persyst/search?session=${state.activeSessionId}&q=${encodeURIComponent(q)}&mode=${mode}`);
        state.persystSearchResults = res.results || [];
        renderPov();
      } catch (e) { toast(`Search failed: ${e.message}`); }
      return;
    }
    if (ev.target.id === "btn-ps-clear") {
      state.persystSearchQuery = "";
      state.persystSearchResults = null;
      renderPov();
      return;
    }
    const injBtn = ev.target.closest("[data-ps-inject]");
    if (injBtn) {
      const ag = injBtn.dataset.psInject;
      const txt = injBtn.dataset.psText;
      switchAgent(ag);
      await apiAction(`/api/send-input?session=${state.activeSessionId}`, {
        agent: ag,
        text: `[Project Memory] ${txt}\r`,
      }, "Could not inject memory");
      toast(`Injected memory into ${ag.toUpperCase()}`, "ok");
      refreshEvents();
      return;
    }
    const psDel = ev.target.closest("[data-ps-del]");
    if (psDel) {
      const id = Number(psDel.dataset.psDel);
      if (!confirm(`Delete memory #${id}?`)) return;
      const res = await apiAction(`/api/persyst/delete?session=${state.activeSessionId}`, { id }, "Delete failed");
      if (res.ok) {
        if (state.persystSearchResults) state.persystSearchResults = state.persystSearchResults.filter((m) => m.id !== id);
        await Promise.all([refreshPersyst(true), refreshEvents()]);
      }
      return;
    }
  });

  document.getElementById("pov-viewer").addEventListener("change", async (ev) => {
    if (ev.target.id === "git-branch-sel") {
      const br = ev.target.value;
      if (!br || br === state.gitData?.branch) return;
      const res = await apiAction(
        `/api/git/action?session=${state.activeSessionId}`,
        { action: "checkout", branch: br },
        "Branch switch failed"
      );
      if (res.ok) {
        toast(`Switched to ${br}`, "ok");
        await Promise.all([refreshGitPanel(), refreshTree(), refreshSessions(), refreshEvents()]);
      } else {
        await refreshGitPanel();
      }
      return;
    }
    if (ev.target.id === "mcp-in-transport" || ev.target.id === "mcp-in-target") {
      const nameEl = document.getElementById("mcp-in-name");
      const tgtEl = document.getElementById("mcp-in-target");
      const trEl = document.getElementById("mcp-in-transport");
      const cmdEl = document.getElementById("mcp-in-cmd");
      const argsEl = document.getElementById("mcp-in-args");
      const urlEl = document.getElementById("mcp-in-url");
      const envEl = document.getElementById("mcp-in-env");
      state.mcpForm = {
        ...state.mcpForm,
        name: nameEl ? nameEl.value : state.mcpForm.name,
        target: tgtEl ? tgtEl.value : state.mcpForm.target,
        transport: trEl ? trEl.value : state.mcpForm.transport,
        command: cmdEl ? cmdEl.value : state.mcpForm.command,
        args: argsEl ? argsEl.value : state.mcpForm.args,
        url: urlEl ? urlEl.value : state.mcpForm.url,
        env: envEl ? envEl.value : state.mcpForm.env,
      };
      if (ev.target.id === "mcp-in-transport") renderPov();
    }
  });

  document.getElementById("pov-viewer").addEventListener("input", (ev) => {
    const id = ev.target.id;
    if (!id) return;
    if (id === "git-commit-msg") {
      state.gitMsgDraft = ev.target.value;
      return;
    }
    if (id === "loop-cmd") {
      state.harnessLoopCmd = ev.target.value;
      return;
    }
    if (id.startsWith("mcp-in-")) {
      const key = {
        "mcp-in-name": "name", "mcp-in-target": "target", "mcp-in-transport": "transport",
        "mcp-in-cmd": "command", "mcp-in-args": "args", "mcp-in-url": "url", "mcp-in-env": "env",
      }[id];
      if (key) state.mcpForm[key] = ev.target.value;
    }
  });

  const povViewerEl = document.getElementById("pov-viewer");
  povViewerEl.addEventListener("wheel", () => {
    const ae = document.activeElement;
    if (ae && povViewerEl.contains(ae) && ae.tagName === "INPUT" && ae.type === "number") {
      ae.blur();
    }
    lastUserPovScrollAt = Date.now();
    povScrollingUntil = Date.now() + 360;
    if (povPendingBgRender) {
      clearTimeout(povPendingBgTimer);
      povPendingBgTimer = setTimeout(flushPendingPovRender, 380);
    }
  }, { passive: true });
  povViewerEl.addEventListener("scroll", () => {
    povScrollingUntil = Date.now() + 260;
    if (povPendingBgRender) {
      clearTimeout(povPendingBgTimer);
      povPendingBgTimer = setTimeout(flushPendingPovRender, 280);
    }
  }, { passive: true });
  povViewerEl.addEventListener("animationend", () => {
    povViewerEl.classList.remove("pov-enter");
  });
  povViewerEl.addEventListener("focusout", () => {
    if (povPendingBgRender) {
      clearTimeout(povPendingBgTimer);
      povPendingBgTimer = setTimeout(flushPendingPovRender, 100);
    }
  });
  document.addEventListener("mousedown", (ev) => {
    const ae = document.activeElement;
    if (ae && povViewerEl.contains(ae) && !povViewerEl.contains(ev.target)) {
      try { ae.blur(); } catch (_) {}
    }
  }, true);

  document.getElementById("pov-viewer").addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter") return;
    if (ev.target.id === "ps-search-q") { ev.preventDefault(); document.getElementById("btn-ps-search")?.click(); }
    else if (ev.target.id === "ps-add-text") { ev.preventDefault(); document.getElementById("btn-ps-add")?.click(); }
    else if (ev.target.id === "ps-ctx-query") { ev.preventDefault(); document.getElementById("btn-ps-ctx")?.click(); }
  });

  async function openFileInPov(relPath, line = null, isLiveUpdate = false) {
    if (!state.activeSessionId || !relPath) return;
    const sameFile = state.selectedFile === relPath;
    state.selectedFile = relPath;
    state.highlightLine = line;
    // Track recent open tabs (up to 6)
    state.openTabs = [relPath, ...state.openTabs.filter((p) => p !== relPath)].slice(0, 6);
    if (!isLiveUpdate) saveUiState(false);
    try {
      const f = await apiGet(`/api/file?session=${state.activeSessionId}&path=${encodeURIComponent(relPath)}`);
      const prev = state.fileCache;
      if (isLiveUpdate && sameFile && prev && prev.path === f.path && prev.mtime === f.mtime && prev.diff === f.diff && prev.status === f.status) {
        return;
      }
      if (isLiveUpdate && sameFile && prev && (Math.abs((f.mtime || 0) - state.lastFileMtime) > 0.2 || prev.diff !== f.diff)) {
        state.lastFreshEditAt = Date.now();
      }
      state.fileCache = f;
      state.lastFileMtime = f.mtime || 0;
      if (state.povMode === "code" || state.povMode === "diff") {
        if (isLiveUpdate) scheduleBackgroundPovRender();
        else renderPov();
      }
      if (state.highlightLine) {
        const target = document.querySelector(`#pov-viewer [data-ln="${state.highlightLine}"]`);
        if (target) scrollPovToElement(target);
      } else if (isLiveUpdate && state.followAI && (Date.now() - lastUserPovScrollAt > 4000)) {
        const curEl = document.querySelector("#pov-viewer .ai-cursor-line");
        if (curEl) scrollPovToElement(curEl);
      } else if (!sameFile) {
        document.getElementById("pov-viewer").scrollTop = 0;
      }
      if (state.treeData) {
        const treeEl = document.getElementById("file-tree");
        const st = treeEl.scrollTop;
        treeEl.innerHTML = renderTreeNodes(state.treeData.tree || [], 0);
        treeEl.scrollTop = st;
      }
      drawCodeMap();
    } catch (_) {}
  }

  document.getElementById("pov-tabs").addEventListener("click", (ev) => {
    const closeEl = ev.target.closest("[data-pov-tab-close]");
    if (closeEl) {
      ev.stopPropagation();
      const target = closeEl.dataset.povTabClose;
      state.openTabs = state.openTabs.filter((p) => p !== target);
      if (state.selectedFile === target) {
        if (state.openTabs.length) openFileInPov(state.openTabs[0]);
        else { state.selectedFile = null; state.fileCache = null; renderPov(); saveUiState(false); }
      } else {
        renderPovTabs();
        saveUiState(false);
      }
      return;
    }
    const tabEl = ev.target.closest("[data-pov-tab]");
    if (tabEl) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      openFileInPov(tabEl.dataset.povTab);
    }
  });

  async function pollLatestFile(force = false) {
    if (!state.activeSessionId) return;
    if (!state.followAI && !force) return;
    try {
      const res = await apiGet(`/api/latest?session=${state.activeSessionId}`);
      if (!res.file) return;
      if (force || res.file !== state.selectedFile || Math.abs((res.mtime || 0) - state.lastFileMtime) > 0.5) {
        await openFileInPov(res.file, null, !force);
      }
    } catch (_) {}
  }

  // ── FLUID FORCE-DIRECTED INTERACTIVE CODE MAP + ARCH + TIMELINE LOG ────
  const mapCanvas = document.getElementById("codemap-canvas");
  const mapCtx = mapCanvas.getContext("2d");
  const mapTooltip = document.getElementById("map-tooltip");
  const mapFilterInput = document.getElementById("map-filter");

  let mapNodes = [];
  let mapById = {};
  let mapAdj = {};
  let mapCollapsed = new Set();
  let mapFilter = "";
  let mapPan = { x: 0, y: 0, zoom: 1 };
  let mapHover = null;
  let mapDragNode = null;
  let mapDragCanvas = null;
  let simEnergy = 0;
  let simRaf = null;
  let lastGraphSig = "";

  function wakePhysics(energy = 1.0) {
    simEnergy = Math.max(simEnergy, energy);
    if (!simRaf && state.mapMode === "files") {
      simRaf = requestAnimationFrame(tickPhysics);
    }
  }

  function buildPhysicsNodes(preservePositions = true) {
    const rawNodes = state.graphData.nodes || [];
    const rawEdges = state.graphData.edges || [];
    const rect = mapCanvas.getBoundingClientRect();
    const cx = (rect.width || 380) / 2;
    const cy = (rect.height || 240) / 2;
    const prevById = preservePositions ? mapById : {};

    const visibleNodes = rawNodes.filter((n) => !(n.kind === "file" && mapCollapsed.has(n.cluster)));
    const clusters = visibleNodes.filter((n) => n.kind === "cluster");
    const clusterAngle = {};
    clusters.forEach((c, i) => {
      clusterAngle[c.cluster] = (i / Math.max(1, clusters.length)) * Math.PI * 2 - Math.PI / 2;
    });

    mapNodes = [];
    mapById = {};
    mapAdj = {};

    const minR = Math.max(80, Math.min(cx, cy));
    const fileCounters = {};

    for (const rn of visibleNodes) {
      const prev = prevById[rn.id];
      let x = cx, y = cy, vx = 0, vy = 0;
      if (prev) {
        x = prev.x; y = prev.y; vx = prev.vx * 0.5; vy = prev.vy * 0.5;
      } else if (rn.kind === "cluster") {
        const a = clusterAngle[rn.cluster] || 0;
        x = cx + Math.cos(a) * (minR * 0.56);
        y = cy + Math.sin(a) * (minR * 0.56);
      } else if (rn.kind === "file") {
        const a = clusterAngle[rn.cluster] || 0;
        const fi = (fileCounters[rn.cluster] = (fileCounters[rn.cluster] || 0) + 1);
        const spread = ((fi % 7) - 3) * 0.28;
        x = cx + Math.cos(a + spread) * (minR * 0.92 + (fi % 2) * 14);
        y = cy + Math.sin(a + spread) * (minR * 0.92 + (fi % 2) * 14);
      }
      const r = rn.kind === "root" ? 9.5 : (rn.kind === "cluster" ? 6.8 : (rn.status ? 5.2 : 4.0));
      const node = { ...rn, x, y, vx, vy, r };
      mapNodes.push(node);
      mapById[node.id] = node;
      mapAdj[node.id] = new Set();
    }

    for (const e of rawEdges) {
      if (mapById[e.from] && mapById[e.to]) {
        mapAdj[e.from].add(e.to);
        mapAdj[e.to].add(e.from);
      }
    }
    wakePhysics(preservePositions ? 0.55 : 1.2);
  }

  function fitGraphToView() {
    if (!mapNodes.length) return;
    const wrap = document.getElementById("map-canvas-wrap");
    const w = wrap.clientWidth || 380, h = wrap.clientHeight || 240;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of mapNodes) {
      if (n.x < minX) minX = n.x;
      if (n.x > maxX) maxX = n.x;
      if (n.y < minY) minY = n.y;
      if (n.y > maxY) maxY = n.y;
    }
    const gw = Math.max(80, maxX - minX + 90);
    const gh = Math.max(80, maxY - minY + 90);
    const zoom = Math.max(0.45, Math.min(1.35, Math.min(w / gw, h / gh)));
    const gcx = (minX + maxX) / 2;
    const gcy = (minY + maxY) / 2;
    mapPan.zoom = zoom;
    mapPan.x = (w / 2 - gcx) * zoom;
    mapPan.y = (h / 2 - gcy) * zoom;
    drawCodeMap();
  }

  function stepPhysics() {
    const nLen = mapNodes.length;
    if (nLen === 0) return 0;
    const wrap = document.getElementById("map-canvas-wrap");
    const cx = (wrap.clientWidth || 380) / 2;
    const cy = (wrap.clientHeight || 240) / 2;

    // 1. Repulsion (O(N^2) for <= 65 nodes = <0.15ms!)
    for (let i = 0; i < nLen; i++) {
      const a = mapNodes[i];
      for (let j = i + 1; j < nLen; j++) {
        const b = mapNodes[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let d2 = dx * dx + dy * dy + 0.01;
        if (d2 > 26000) continue;
        const d = Math.sqrt(d2);
        const rep = (a.kind === "cluster" && b.kind === "cluster") ? 1900 : (a.kind === "root" || b.kind === "root" ? 1300 : 720);
        const f = rep / d2;
        const fx = (dx / d) * f;
        const fy = (dy / d) * f;
        if (a !== mapDragNode) { a.vx -= fx; a.vy -= fy; }
        if (b !== mapDragNode) { b.vx += fx; b.vy += fy; }
      }
    }

    // 2. Spring attraction along edges
    for (const e of state.graphData.edges || []) {
      const a = mapById[e.from], b = mapById[e.to];
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 0.01;
      const target = e.kind === "dir" ? 82 : (e.kind === "contains" ? 46 : 95);
      const k = e.kind === "import" ? 0.016 : 0.048;
      const f = (d - target) * k;
      const fx = (dx / d) * f;
      const fy = (dy / d) * f;
      if (a !== mapDragNode) { a.vx += fx; a.vy += fy; }
      if (b !== mapDragNode) { b.vx -= fx; b.vy -= fy; }
    }

    // 3. Gentle centering gravity + velocity integration
    let totalMotion = 0;
    for (const n of mapNodes) {
      if (n === mapDragNode) { n.vx = 0; n.vy = 0; continue; }
      const grav = n.kind === "root" ? 0.06 : 0.008;
      n.vx += (cx - n.x) * grav;
      n.vy += (cy - n.y) * grav;
      n.vx *= 0.82;
      n.vy *= 0.82;
      // Cap speed to avoid jitter
      const spd = Math.hypot(n.vx, n.vy);
      if (spd > 14) { n.vx = (n.vx / spd) * 14; n.vy = (n.vy / spd) * 14; }
      n.x += n.vx;
      n.y += n.vy;
      totalMotion += spd;
    }
    return totalMotion / nLen;
  }

  let simSlowTimer = null;
  function tickPhysics() {
    simRaf = null;
    if (state.mapMode !== "files" || document.hidden || document.getElementById("right-col")?.classList.contains("hidden")) return;
    const avgMotion = stepPhysics();
    drawCodeMap();
    const activeSim = mapDragNode || mapHover || avgMotion > 0.06 || simEnergy > 0.04;
    if (activeSim) {
      simEnergy *= 0.94;
      simRaf = requestAnimationFrame(tickPhysics);
    } else if (mapNodes.some((n) => n.recent)) {
      clearTimeout(simSlowTimer);
      simSlowTimer = setTimeout(() => {
        if (!simRaf && state.mapMode === "files" && !document.hidden) simRaf = requestAnimationFrame(tickPhysics);
      }, 140);
    }
  }

  function layoutGraph() {
    buildPhysicsNodes(true);
  }

  const FILE_NODE_COLORS = {
    js: "#fbbf24", mjs: "#fbbf24", cjs: "#fbbf24",
    ts: "#38bdf8", tsx: "#38bdf8", jsx: "#fb923c",
    py: "#60a5fa", rs: "#fb923c", go: "#22d3ee",
    html: "#fb7185", svg: "#fb7185",
    css: "#c084fc", scss: "#c084fc",
    json: "#4ade80", md: "#34d399", mdc: "#34d399", sh: "#4ade80",
    sql: "#2dd4bf", yml: "#c084fc", yaml: "#c084fc", toml: "#fb923c",
  };

  function fileNodeColor(label) {
    const ext = label && label.includes(".") ? label.split(".").pop().toLowerCase() : "";
    return FILE_NODE_COLORS[ext] || "#8ea4d2";
  }

  function drawCodeMap() {
    if (state.mapMode !== "files") return;
    const wrap = document.getElementById("map-canvas-wrap");
    const dpr = window.devicePixelRatio || 1;
    const w = wrap.clientWidth, h = wrap.clientHeight;
    if (w < 20 || h < 20) return;

    if (mapCanvas.width !== Math.floor(w * dpr) || mapCanvas.height !== Math.floor(h * dpr)) {
      mapCanvas.width = Math.floor(w * dpr);
      mapCanvas.height = Math.floor(h * dpr);
    }

    const ctx = mapCtx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.save();
    ctx.translate(w / 2 + mapPan.x, h / 2 + mapPan.y);
    ctx.scale(mapPan.zoom, mapPan.zoom);
    ctx.translate(-w / 2, -h / 2);

    // IMPORTANT: Only dim non-neighbors while actively HOVERING a node (never dim at rest!)
    const focusNode = mapHover;
    const focusSet = new Set();
    if (focusNode) {
      focusSet.add(focusNode.id);
      for (const nb of mapAdj[focusNode.id] || []) focusSet.add(nb);
    }

    const q = mapFilter.trim().toLowerCase();
    const nowSec = performance.now() / 1000;

    // 1) Draw crisp luminous edges
    for (const e of state.graphData.edges || []) {
      const a = mapById[e.from], b = mapById[e.to];
      if (!a || !b) continue;
      const connectedFocus = focusNode && (e.from === focusNode.id || e.to === focusNode.id);
      const dimmed = focusNode && !connectedFocus;

      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      if (connectedFocus) {
        ctx.strokeStyle = e.kind === "import" ? "rgba(56, 189, 248, 0.92)" : "rgba(245, 197, 112, 0.85)";
        ctx.lineWidth = 1.8;
      } else if (dimmed) {
        ctx.strokeStyle = "rgba(110, 128, 168, 0.16)";
        ctx.lineWidth = 0.85;
      } else if (e.kind === "import") {
        ctx.strokeStyle = "rgba(56, 189, 248, 0.58)";
        ctx.lineWidth = 1.3;
      } else if (e.kind === "dir") {
        ctx.strokeStyle = "rgba(224, 175, 104, 0.42)";
        ctx.lineWidth = 1.25;
      } else {
        ctx.strokeStyle = "rgba(130, 152, 200, 0.34)";
        ctx.lineWidth = 1.0;
      }
      ctx.stroke();

      // Animated data-flow pulse on hovered edges AND import links
      if (connectedFocus) {
        const pt = (nowSec * 0.95) % 1;
        const px = a.x + (b.x - a.x) * pt;
        const py = a.y + (b.y - a.y) * pt;
        ctx.beginPath();
        ctx.arc(px, py, 2.5, 0, Math.PI * 2);
        ctx.fillStyle = e.kind === "import" ? "#38bdf8" : "#f5c570";
        ctx.fill();
      }
    }

    // 2) Draw luminous color-coded nodes
    for (const n of mapNodes) {
      const isSel = n.path && n.path === state.selectedFile;
      const isHov = mapHover && mapHover.id === n.id;
      const isMatch = q && ((n.path || n.label).toLowerCase().includes(q));
      const dimmed = (focusNode && !focusSet.has(n.id) && !isMatch) || (q && !isMatch);

      let fill = "#8ea4d2";
      let glowRgba = "rgba(122, 162, 247, 0.28)";
      if (n.kind === "root") {
        fill = "#f5c570";
        glowRgba = "rgba(245, 197, 112, 0.48)";
      } else if (n.kind === "cluster") {
        fill = mapCollapsed.has(n.cluster) ? "#c084fc" : (n.mod_count ? "#f59e0b" : "#7aa2f7");
        glowRgba = mapCollapsed.has(n.cluster) ? "rgba(192, 132, 252, 0.38)" : (n.mod_count ? "rgba(245, 158, 11, 0.42)" : "rgba(122, 162, 247, 0.34)");
      } else if (n.status === "??" || n.status === "A") {
        fill = "#4ade80";
        glowRgba = "rgba(74, 222, 128, 0.55)";
      } else if (n.status) {
        fill = "#f59e0b";
        glowRgba = "rgba(245, 158, 11, 0.55)";
      } else {
        fill = fileNodeColor(n.label);
        glowRgba = null;
      }
      if (isMatch) {
        fill = "#fde047";
        glowRgba = "rgba(253, 224, 71, 0.65)";
      }

      ctx.globalAlpha = dimmed ? 0.36 : 1.0;

      // Ambient radial glow halo
      if (glowRgba || isSel || isHov) {
        const gr = n.r + (n.kind === "root" ? 10 : 6);
        const grad = ctx.createRadialGradient(n.x, n.y, n.r * 0.4, n.x, n.y, gr);
        grad.addColorStop(0, glowRgba || "rgba(245, 197, 112, 0.45)");
        grad.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.beginPath();
        ctx.arc(n.x, n.y, gr, 0, Math.PI * 2);
        ctx.fillStyle = grad;
        ctx.fill();
      }

      if (n.recent) {
        const pulseR = n.r + 5 + Math.sin(nowSec * 4) * 2.5;
        ctx.beginPath(); ctx.arc(n.x, n.y, pulseR, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(56, 189, 248, 0.78)"; ctx.lineWidth = 1.5; ctx.stroke();
      }
      if (isSel || isHov) {
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r + 4.2, 0, Math.PI * 2);
        ctx.strokeStyle = isHov ? "#38bdf8" : "#f5c570"; ctx.lineWidth = 1.8; ctx.stroke();
      }

      // Crisp node core + bright inner specular dot
      const rad = isHov ? n.r + 2.0 : n.r;
      ctx.beginPath();
      ctx.arc(n.x, n.y, rad, 0, Math.PI * 2);
      ctx.fillStyle = fill;
      ctx.fill();

      if (n.kind !== "file" || isSel || isHov) {
        ctx.beginPath();
        ctx.arc(n.x - rad * 0.25, n.y - rad * 0.25, Math.max(1.2, rad * 0.32), 0, Math.PI * 2);
        ctx.fillStyle = "rgba(255, 255, 255, 0.55)";
        ctx.fill();
      }

      // Crisp readable labels
      const showLabel = n.kind === "root" || n.kind === "cluster" || isSel || isHov || isMatch || (focusNode && focusSet.has(n.id)) || mapPan.zoom >= 1.45;
      if (showLabel) {
        ctx.font = n.kind === "root" ? '700 11px Inter, sans-serif' : '600 9.8px "JetBrainsMono Nerd Font", monospace';
        const txt = (n.kind === "cluster" && mapCollapsed.has(n.cluster)) ? `${n.label} [+]` : n.label;
        ctx.textAlign = "center";
        const tw = ctx.measureText(txt).width + 8;
        ctx.fillStyle = "rgba(8, 10, 16, 0.84)";
        ctx.fillRect(n.x - tw / 2, n.y - rad - 16, tw, 13);
        ctx.fillStyle = (isSel || isHov || isMatch) ? "#ffffff" : (n.kind === "root" ? "#f5c570" : "#dde6f8");
        ctx.fillText(txt, n.x, n.y - rad - 6.5);
      }
    }
    ctx.globalAlpha = 1.0;
    ctx.restore();
  }

  function screenToWorld(sx, sy) {
    const w = mapCanvas.clientWidth, h = mapCanvas.clientHeight;
    return { x: (sx - w / 2 - mapPan.x) / mapPan.zoom + w / 2, y: (sy - h / 2 - mapPan.y) / mapPan.zoom + h / 2 };
  }

  function hitTestNode(sx, sy) {
    const wp = screenToWorld(sx, sy);
    for (let i = mapNodes.length - 1; i >= 0; i--) {
      const n = mapNodes[i];
      if (Math.hypot(wp.x - n.x, wp.y - n.y) <= (n.r + 7) / Math.max(0.6, mapPan.zoom)) return n;
    }
    return null;
  }

  mapCanvas.addEventListener("mousemove", (ev) => {
    const rect = mapCanvas.getBoundingClientRect();
    const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
    if (mapDragNode) {
      const wp = screenToWorld(sx, sy);
      mapDragNode.x = wp.x;
      mapDragNode.y = wp.y;
      mapDragNode.vx = 0;
      mapDragNode.vy = 0;
      if (Math.hypot(ev.clientX - mapDragNode._sx, ev.clientY - mapDragNode._sy) > 4) mapDragNode._moved = true;
      wakePhysics(0.8);
      return;
    }
    if (mapDragCanvas) {
      mapPan.x = mapDragCanvas.px + (ev.clientX - mapDragCanvas.sx);
      mapPan.y = mapDragCanvas.py + (ev.clientY - mapDragCanvas.sy);
      drawCodeMap();
      return;
    }
    const hit = hitTestNode(sx, sy);
    if (hit !== mapHover) {
      mapHover = hit;
      mapCanvas.style.cursor = hit ? "pointer" : "grab";
      wakePhysics(0.15);
      drawCodeMap();
    }
    if (hit) {
      mapTooltip.classList.remove("hidden");
      const sz = hit.size != null ? ` · ${(hit.size / 1024).toFixed(1)}KB` : "";
      const st = hit.status ? ` [${hit.status === "??" ? "NEW" : hit.status}]` : "";
      const hint = hit.kind === "cluster" ? " (dbl-click to toggle)" : "";
      mapTooltip.textContent = `${hit.path || hit.label}${st}${sz}${hint}`;
      mapTooltip.style.left = `${Math.max(6, Math.min(rect.width - 170, sx + 12))}px`;
      mapTooltip.style.top = `${Math.max(34, sy - 26)}px`;
    } else {
      mapTooltip.classList.add("hidden");
    }
  });

  mapCanvas.addEventListener("mousedown", (ev) => {
    const rect = mapCanvas.getBoundingClientRect();
    const hit = hitTestNode(ev.clientX - rect.left, ev.clientY - rect.top);
    if (hit) {
      mapDragNode = hit;
      mapDragNode._sx = ev.clientX;
      mapDragNode._sy = ev.clientY;
      mapDragNode._moved = false;
      mapCanvas.style.cursor = "grabbing";
      wakePhysics(0.9);
    } else {
      mapDragCanvas = { sx: ev.clientX, sy: ev.clientY, px: mapPan.x, py: mapPan.y };
      mapCanvas.style.cursor = "grabbing";
    }
  });

  window.addEventListener("mouseup", () => {
    if (mapDragNode) {
      const clicked = !mapDragNode._moved ? mapDragNode : null;
      mapDragNode = null;
      mapCanvas.style.cursor = mapHover ? "pointer" : "grab";
      if (clicked && clicked.kind === "file" && clicked.path) {
        state.followAI = false;
        document.getElementById("btn-follow-ai").classList.remove("active");
        setPovMode("code");
        openFileInPov(clicked.path);
      }
      wakePhysics(0.4);
    }
    if (mapDragCanvas) {
      mapDragCanvas = null;
      mapCanvas.style.cursor = "grab";
    }
  });

  window.addEventListener("blur", () => {
    if (mapDragNode) {
      mapDragNode = null;
      mapCanvas.style.cursor = "grab";
    }
    if (mapDragCanvas) {
      mapDragCanvas = null;
      mapCanvas.style.cursor = "grab";
    }
  });

  mapCanvas.addEventListener("dblclick", (ev) => {
    const rect = mapCanvas.getBoundingClientRect();
    const hit = hitTestNode(ev.clientX - rect.left, ev.clientY - rect.top);
    if (hit && hit.kind === "cluster") {
      if (mapCollapsed.has(hit.cluster)) mapCollapsed.delete(hit.cluster);
      else mapCollapsed.add(hit.cluster);
      buildPhysicsNodes(true);
    } else if (!hit) {
      fitGraphToView();
    }
  });

  mapCanvas.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const rect = mapCanvas.getBoundingClientRect();
    const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
    const before = screenToWorld(sx, sy);
    const factor = ev.deltaY < 0 ? 1.14 : 0.88;
    mapPan.zoom = Math.max(0.35, Math.min(3.2, mapPan.zoom * factor));
    const after = screenToWorld(sx, sy);
    mapPan.x += (after.x - before.x) * mapPan.zoom;
    mapPan.y += (after.y - before.y) * mapPan.zoom;
    drawCodeMap();
  }, { passive: false });

  mapFilterInput.addEventListener("input", (ev) => {
    mapFilter = ev.target.value;
    drawCodeMap();
  });
  document.getElementById("btn-map-zin").addEventListener("click", () => { mapPan.zoom = Math.min(3.2, mapPan.zoom * 1.2); drawCodeMap(); });
  document.getElementById("btn-map-zout").addEventListener("click", () => { mapPan.zoom = Math.max(0.35, mapPan.zoom * 0.82); drawCodeMap(); });
  document.getElementById("btn-map-fit").addEventListener("click", fitGraphToView);
  document.getElementById("btn-map-sim").addEventListener("click", () => {
    for (const n of mapNodes) { n.vx += (Math.random() - 0.5) * 14; n.vy += (Math.random() - 0.5) * 14; }
    wakePhysics(1.4);
  });

  function archLayerIcon(layer) {
    const l = (layer || "").toUpperCase();
    if (l.includes("FRONT")) {
      return '<svg class="ui-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="2" y="3" width="12" height="10" rx="1.8"/><line x1="2" y1="6" x2="14" y2="6"/></svg>';
    }
    if (l.includes("BACK")) {
      return '<svg class="ui-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="2.5" y="2.5" width="11" height="4.5" rx="1.2"/><rect x="2.5" y="9" width="11" height="4.5" rx="1.2"/><circle cx="5" cy="4.7" r="0.7" fill="currentColor"/><circle cx="5" cy="11.2" r="0.7" fill="currentColor"/></svg>';
    }
    if (l.includes("DATA")) {
      return '<svg class="ui-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><ellipse cx="8" cy="4" rx="4.8" ry="1.8"/><path d="M3.2 4v8c0 1 2.1 1.8 4.8 1.8s4.8-.8 4.8-1.8V4"/><path d="M3.2 8c0 1 2.1 1.8 4.8 1.8s4.8-.8 4.8-1.8"/></svg>';
    }
    return '<svg class="ui-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><path d="M4 2.5h5.5l2.5 2.5v8.5H4z"/><line x1="6" y1="8" x2="10" y2="8"/><line x1="6" y1="10.5" x2="9" y2="10.5"/></svg>';
  }

  function renderArchView() {
    const el = document.getElementById("arch-view");
    const layers = state.graphData.arch || [];
    if (!layers.length) { el.innerHTML = `<div class="diff-empty">No source layers detected yet.</div>`; return; }
    el.innerHTML = layers.map((ly, idx) => `
      <div class="arch-card ${ly.mod_count ? "active-mod" : ""}">
        <div class="arch-head">
          <span class="arch-layer-wrap">
            <span class="arch-ico-box">${archLayerIcon(ly.layer)}</span>
            <span class="arch-layer">${escHtml(ly.layer)} · ${ly.count}</span>
          </span>
          <span class="arch-sub">${ly.mod_count ? `<b style="color:var(--gold)">${ly.mod_count} mod</b>` : escHtml(ly.subtitle)}</span>
        </div>
        <div class="arch-chips">${ly.samples.map((p) => `<span class="arch-chip" data-arch-file="${escHtml(p)}">${escHtml(p.split("/").slice(-2).join("/"))}</span>`).join("")}</div>
      </div>${idx < layers.length - 1 ? '<div class="arch-stem"><span class="arch-stem-dot"></span></div>' : ""}`).join("");
  }

  document.getElementById("arch-view").addEventListener("click", (ev) => {
    const chip = ev.target.closest("[data-arch-file]");
    if (chip) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      setPovMode("code");
      openFileInPov(chip.dataset.archFile);
    }
  });

  async function refreshEvents() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/events?session=${state.activeSessionId}`);
      state.events = data.events || [];
      if (state.mapMode === "log") renderLogView();
    } catch (_) {}
  }

  function renderLogView() {
    const el = document.getElementById("log-view");
    if (!state.events.length) { el.innerHTML = `<div class="diff-empty">No events recorded yet.</div>`; return; }
    el.innerHTML = state.events.map((e) => `
      <div class="log-row ${e.path ? "clickable" : ""}" ${e.path ? `data-log-file="${escHtml(e.path)}"` : ""}>
        <span class="log-ts">${escHtml(e.ts)}</span>
        <span class="log-tag ${escHtml(e.kind)}">${escHtml(e.kind)}</span>
        <span class="log-msg">${escHtml(e.msg)}</span>
      </div>`).join("");
  }

  document.getElementById("log-view").addEventListener("click", (ev) => {
    const row = ev.target.closest("[data-log-file]");
    if (row) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      setPovMode("diff");
      openFileInPov(row.dataset.logFile);
    }
  });

  async function refreshGraph() {
    if (!state.activeSessionId) return;
    try {
      const data = await apiGet(`/api/graph?session=${state.activeSessionId}`);
      const sig = JSON.stringify((data.nodes || []).map((n) => [n.id, n.status, n.recent]));
      state.graphData = data;
      document.getElementById("map-file-count").textContent = `${data.total_files || 0} files`;
      if (sig !== lastGraphSig) {
        const firstLoad = !lastGraphSig;
        lastGraphSig = sig;
        buildPhysicsNodes(!firstLoad);
        if (firstLoad) setTimeout(fitGraphToView, 650);
      } else {
        drawCodeMap();
      }
      renderArchView();
    } catch (_) {}
  }

  async function refreshArchitectures() {
    if (!state.activeSessionId) return;
    try {
      state.architecturesData = await apiGet(`/api/architectures?session=${state.activeSessionId}`);
      if (state.mapMode === "architectures") renderArchitecturesView();
    } catch (_) {}
  }

  function renderArchitecturesView() {
    const el = document.getElementById("architectures-view");
    if (!el) return;
    const d = state.architecturesData;
    if (!d) {
      el.innerHTML = `<div class="diff-empty">Scanning system architecture blueprint…</div>`;
      return;
    }
    const sum = d.summary || {};
    const sub = state.arch2Subtab || "flow";
    const entries = d.entrypoints || [];
    const uiMods = d.ui_modules || [];
    const coreMods = d.core_modules || [];
    const routes = d.routes || [];
    const assets = d.data_assets || [];
    const svcs = d.services || [];
    const allMods = [...coreMods, ...uiMods];

    const headerBar = `
      <div class="arch2-bar">
        <div class="arch2-subtabs">
          <button class="arch2-tab ${sub === "flow" ? "active" : ""}" data-arch2-sub="flow">System Flow</button>
          <button class="arch2-tab ${sub === "modules" ? "active" : ""}" data-arch2-sub="modules">Modules (${allMods.length})</button>
          <button class="arch2-tab ${sub === "routes" ? "active" : ""}" data-arch2-sub="routes">APIs &amp; Routes (${routes.length})</button>
        </div>
        <button id="btn-arch2-rescan" class="btn-tiny" title="Rescan codebase architecture">↻ Rescan</button>
      </div>
      <div class="arch2-kpis">
        <div class="arch2-kpi"><b>${sum.modules || 0}</b><span>Modules</span></div>
        <div class="arch2-kpi"><b>${sum.routes || 0}</b><span>Routes</span></div>
        <div class="arch2-kpi"><b>${sum.edges || 0}</b><span>Imports</span></div>
        <div class="arch2-kpi"><b>${sum.services || 0}</b><span>Services</span></div>
      </div>`;

    let bodyHtml = "";
    if (sub === "flow") {
      const entryNodes = [
        ...entries.map((e) => `<span class="arch2-node ${e.status ? "mod" : ""}" data-arch2-file="${escHtml(e.path)}" title="${escHtml(e.path)}"><span class="arch2-node-tag">${escHtml(e.kind || "Entry")}</span>${escHtml(e.name)}</span>`),
        ...uiMods.filter((u) => !entries.some((e) => e.path === u.path)).slice(0, 5).map((u) => `<span class="arch2-node ${u.status ? "mod" : ""}" data-arch2-file="${escHtml(u.path)}" title="${escHtml(u.path)} · ${u.loc}L"><span class="arch2-node-tag">UI</span>${escHtml(u.name)}</span>`),
      ].join("") || `<span class="arch2-tier-sub">No entrypoints detected</span>`;

      const routeNodes = routes.slice(0, 8).map((r) => {
        const mCls = r.ws ? "WS" : (["GET", "POST", "DELETE"].includes(r.method) ? r.method : "GET");
        return `<span class="arch2-node" data-arch2-file="${escHtml(r.path)}" title="${escHtml(r.method)} ${escHtml(r.route)} → ${escHtml(r.path)}"><span class="arch2-method ${mCls}" style="min-width:26px">${escHtml(r.ws ? "WS" : r.method)}</span>${escHtml(r.route)}</span>`;
      }).join("") || `<span class="arch2-tier-sub">No HTTP / WebSocket routes detected</span>`;

      const coreNodes = coreMods.map((m) => {
        const deg = (m.imports?.length || 0) + (m.imported_by?.length || 0);
        return `<span class="arch2-node ${m.status ? "mod" : ""}" data-arch2-file="${escHtml(m.path)}" title="${escHtml(m.path)} · ${m.loc}L · ${m.classes?.length || 0} classes · ${deg} links">${escHtml(m.name)}${deg ? `<span class="arch2-node-tag">${deg}</span>` : ""}</span>`;
      }).join("") || `<span class="arch2-tier-sub">No core modules detected</span>`;

      const dataSvcNodes = [
        ...assets.slice(0, 6).map((a) => `<span class="arch2-node ${a.status ? "mod" : ""}" data-arch2-file="${escHtml(a.path)}" title="${escHtml(a.path)}"><span class="arch2-node-tag">${escHtml(a.ext.toUpperCase())}</span>${escHtml(a.name)}</span>`),
        ...svcs.slice(0, 6).map((sv) => `<span class="arch2-node" ${sv.url ? `data-arch2-url="${escHtml(sv.url)}"` : ""} title="${escHtml(sv.kind)}"><span class="arch2-node-tag ${sv.live ? "live" : ""}">${sv.live ? "LIVE" : "OFF"}</span>${escHtml(sv.name)}</span>`),
      ].join("") || `<span class="arch2-tier-sub">No data assets or runtime services</span>`;

      bodyHtml = `
        <div class="arch2-flow">
          <div class="arch2-tier">
            <div class="arch2-tier-hdr">
              <span class="arch2-tier-title">1 · Entrypoints &amp; UI</span>
              <span class="arch2-tier-sub">${entries.length} entries · ${uiMods.length} UI</span>
            </div>
            <div class="arch2-nodes">${entryNodes}</div>
          </div>
          <div class="arch-stem"><span class="arch-stem-dot"></span></div>
          <div class="arch2-tier">
            <div class="arch2-tier-hdr">
              <span class="arch2-tier-title">2 · API &amp; Transport Layer</span>
              <span class="arch2-tier-sub">${routes.length} endpoints</span>
            </div>
            <div class="arch2-nodes">${routeNodes}</div>
          </div>
          <div class="arch-stem"><span class="arch-stem-dot"></span></div>
          <div class="arch2-tier">
            <div class="arch2-tier-hdr">
              <span class="arch2-tier-title">3 · Core Modules &amp; Engines</span>
              <span class="arch2-tier-sub">${coreMods.length} modules · ${sum.edges || 0} links</span>
            </div>
            <div class="arch2-nodes">${coreNodes}</div>
          </div>
          <div class="arch-stem"><span class="arch-stem-dot"></span></div>
          <div class="arch2-tier">
            <div class="arch2-tier-hdr">
              <span class="arch2-tier-title">4 · Data Assets &amp; Runtime Services</span>
              <span class="arch2-tier-sub">${assets.length} assets · ${svcs.length} services</span>
            </div>
            <div class="arch2-nodes">${dataSvcNodes}</div>
          </div>
        </div>`;
    } else if (sub === "modules") {
      bodyHtml = allMods.length ? allMods.map((m) => `
        <div class="arch2-mod-card" data-arch2-file="${escHtml(m.path)}">
          <div class="arch2-mod-top">
            <span class="arch2-mod-name">${escHtml(m.path)}</span>
            <span class="arch2-mod-meta">${m.loc}L · ${m.layer.toUpperCase()}${m.imported_by?.length ? ` · ←${m.imported_by.length}` : ""}</span>
          </div>
          <div class="arch2-mod-syms">
            ${(m.classes || []).map((c) => `<span class="arch2-sym cls">class ${escHtml(c)}</span>`).join("")}
            ${(m.funcs || []).slice(0, 4).map((fn) => `<span class="arch2-sym">${escHtml(fn)}()</span>`).join("")}
            ${(m.imports || []).slice(0, 4).map((imp) => `<span class="arch2-sym imp">→ ${escHtml(imp.split("/").pop())}</span>`).join("")}
          </div>
        </div>`).join("") : `<div class="diff-empty">No source modules found in this workspace.</div>`;
    } else {
      bodyHtml = routes.length ? routes.map((r) => {
        const mCls = r.ws ? "WS" : (["GET", "POST", "DELETE"].includes(r.method) ? r.method : "GET");
        return `
          <div class="arch2-route-row" data-arch2-file="${escHtml(r.path)}">
            <span class="arch2-method ${mCls}">${escHtml(r.ws ? "WS" : r.method)}</span>
            <span class="arch2-route-path" title="${escHtml(r.route)}">${escHtml(r.route)}</span>
            <span class="arch2-route-file">${escHtml(r.path)}</span>
          </div>`;
      }).join("") : `<div class="diff-empty">No API or WebSocket routes detected in this workspace.</div>`;
    }

    el.innerHTML = headerBar + bodyHtml;
  }

  document.getElementById("architectures-view").addEventListener("click", (ev) => {
    const subBtn = ev.target.closest("[data-arch2-sub]");
    if (subBtn) {
      state.arch2Subtab = subBtn.dataset.arch2Sub;
      renderArchitecturesView();
      saveUiState(false);
      return;
    }
    if (ev.target.id === "btn-arch2-rescan") {
      refreshArchitectures();
      return;
    }
    const urlNode = ev.target.closest("[data-arch2-url]");
    if (urlNode) {
      apiAction("/api/open-url", { url: urlNode.dataset.arch2Url }, "Could not open service URL");
      return;
    }
    const fileNode = ev.target.closest("[data-arch2-file]");
    if (fileNode) {
      state.followAI = false;
      document.getElementById("btn-follow-ai").classList.remove("active");
      setPovMode("code");
      openFileInPov(fileNode.dataset.arch2File);
    }
  });

  function setMapMode(mode, persist = true) {
    state.mapMode = mode;
    document.getElementById("btn-map-files")?.classList.toggle("active", mode === "files");
    document.getElementById("btn-map-arch")?.classList.toggle("active", mode === "arch");
    document.getElementById("btn-map-architectures")?.classList.toggle("active", mode === "architectures");
    document.getElementById("btn-map-log")?.classList.toggle("active", mode === "log");
    document.getElementById("map-canvas-wrap")?.classList.toggle("hidden", mode !== "files");
    document.getElementById("arch-view")?.classList.toggle("hidden", mode !== "arch");
    document.getElementById("architectures-view")?.classList.toggle("hidden", mode !== "architectures");
    document.getElementById("log-view")?.classList.toggle("hidden", mode !== "log");
    if (mode === "files") { layoutGraph(); drawCodeMap(); }
    else if (mode === "arch") renderArchView();
    else if (mode === "architectures") {
      if (state.architecturesData) renderArchitecturesView();
      refreshArchitectures();
    }
    else renderLogView();
    if (persist) saveUiState(false);
  }

  // ── COMMAND PALETTE (Ctrl+K / Ctrl+P) ──────────────────────────────────
  const palOverlay = document.getElementById("palette-overlay");
  const palInput = document.getElementById("palette-input");
  const palList = document.getElementById("palette-list");
  let palItems = [];
  let palIdx = 0;

  function buildPaletteItems() {
    const items = [
      { cat: "AGENT", title: "Switch to Antigravity (agy)", kbd: "Alt+1", run: () => switchAgent("agy") },
      { cat: "AGENT", title: "Switch to OpenCode", kbd: "Alt+2", run: () => switchAgent("opencode") },
      { cat: "AGENT", title: "Switch to Shell (zsh)", kbd: "Alt+3", run: () => switchAgent("shell") },
      { cat: "VIEW", title: "Toggle Split View (agy | opencode)", kbd: "Alt+S", run: () => document.getElementById("btn-toggle-split").click() },
      { cat: "VIEW", title: "AI POV: Code View", kbd: "", run: () => setPovMode("code") },
      { cat: "VIEW", title: "AI POV: Git Diff View", kbd: "", run: () => setPovMode("diff") },
      { cat: "VIEW", title: "AI POV: Git Control & Commits", kbd: "", run: () => setPovMode("git") },
      { cat: "VIEW", title: "AI POV: Codebase Stats & Hotspots", kbd: "", run: () => setPovMode("stats") },
      { cat: "VIEW", title: "AI POV: Token Usage & Context Telemetry", kbd: "", run: () => { document.getElementById("right-col").classList.remove("hidden"); setPovMode("tokens"); } },
      { cat: "MCP", title: "MCP Server Hub (Antigravity / OpenCode / Project)", kbd: "", run: () => { document.getElementById("right-col").classList.remove("hidden"); setPovMode("mcp"); } },
      { cat: "HARNESS", title: "Meta-Harness: Worktrees, Verify Loop & API Bridge", kbd: "", run: () => { document.getElementById("right-col").classList.remove("hidden"); setPovMode("harness"); } },
      { cat: "MEMORY", title: "Project Memory Hub (Search, Save, Context Pack)", kbd: "", run: () => { document.getElementById("right-col").classList.remove("hidden"); setPovMode("persyst"); } },
      { cat: "MEMORY", title: "Ingest Recent Git Commits into Memory", kbd: "", run: async () => { const r = await apiAction(`/api/persyst/ingest?session=${state.activeSessionId}`, { count: 20 }, "Ingest failed"); if (r.ok) { toast("Ingested git commits into memory", "ok"); refreshPersyst(true); } } },
      { cat: "ALERT", title: "Toggle Agent Completion Notifications & Chime", kbd: "", run: () => document.getElementById("btn-toggle-notify").click() },
      { cat: "VIEW", title: "Radar: Interactive Code Map", kbd: "", run: () => setMapMode("files") },
      { cat: "VIEW", title: "Radar: Architecture Stack", kbd: "", run: () => setMapMode("arch") },
      { cat: "VIEW", title: "Radar: Deep System Architectures Blueprint", kbd: "", run: () => setMapMode("architectures") },
      { cat: "VIEW", title: "Radar: Live Event Timeline Log", kbd: "", run: () => setMapMode("log") },
      { cat: "SEARCH", title: "Ripgrep Full-Repo Code Search", kbd: "Ctrl+Shift+F", run: () => setExpMode("search") },
      { cat: "TERM", title: "Open Native Ghostty in Repo", kbd: "", run: () => apiAction(`/api/open-ghostty?session=${state.activeSessionId}`, {}, "Ghostty not available") },
      { cat: "SESSION", title: "Add New Project Workspace…", kbd: "", run: openNewModal },
    ];
    for (const t of state.tasks) {
      items.push({ cat: "RUN", title: t.label, kbd: "shell", run: () => runInShell(t.cmd) });
    }
    for (const p of state.flatFiles.slice(0, 250)) {
      items.push({
        cat: "FILE", title: p, kbd: "",
        run: () => {
          state.followAI = false;
          document.getElementById("btn-follow-ai").classList.remove("active");
          setPovMode("code");
          openFileInPov(p);
        },
      });
    }
    return items;
  }

  function renderPalette() {
    const raw = palInput.value.trim().toLowerCase();
    const all = buildPaletteItems();
    // "file <query>" is the Quick File Jump prefix used by Ctrl+P.
    const fileMode = raw === "file" || raw.startsWith("file ");
    const catFilter = fileMode ? "FILE" : null;
    const q = fileMode ? raw.slice(4).trim() : raw;
    let items = catFilter ? all.filter((it) => it.cat === catFilter) : all;
    if (q) items = items.filter((it) => it.title.toLowerCase().includes(q) || it.cat.toLowerCase().includes(q));
    palItems = items.slice(0, q ? 30 : 20);
    palIdx = Math.min(palIdx, Math.max(0, palItems.length - 1));
    palList.innerHTML = palItems.map((it, idx) => `
      <div class="pal-item ${idx === palIdx ? "active" : ""}" data-pal-idx="${idx}">
        <div class="pal-left">
          <span class="pal-cat">${escHtml(it.cat)}</span>
          <span class="pal-title">${escHtml(it.title)}</span>
        </div>
        <span class="pal-kbd">${escHtml(it.kbd)}</span>
      </div>`).join("");
  }

  function openPalette(prefill = "") {
    palOverlay.classList.remove("hidden");
    palInput.value = prefill;
    palIdx = 0;
    renderPalette();
    palInput.focus();
  }
  function closePalette() { palOverlay.classList.add("hidden"); }

  palInput.addEventListener("input", () => { palIdx = 0; renderPalette(); });
  palInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") { closePalette(); return; }
    if (ev.key === "ArrowDown") { ev.preventDefault(); palIdx = Math.min(palItems.length - 1, palIdx + 1); renderPalette(); return; }
    if (ev.key === "ArrowUp") { ev.preventDefault(); palIdx = Math.max(0, palIdx - 1); renderPalette(); return; }
    if (ev.key === "Enter" && palItems[palIdx]) { ev.preventDefault(); const fn = palItems[palIdx].run; closePalette(); fn(); }
  });
  palList.addEventListener("click", (ev) => {
    const row = ev.target.closest("[data-pal-idx]");
    if (row && palItems[Number(row.dataset.palIdx)]) {
      const fn = palItems[Number(row.dataset.palIdx)].run;
      closePalette();
      fn();
    }
  });
  palOverlay.addEventListener("click", (ev) => { if (ev.target === palOverlay) closePalette(); });

  // ── GLOBAL SHORTCUTS & CONTROLS ────────────────────────────────────────
  window.addEventListener("keydown", (ev) => {
    if (ev.ctrlKey && !ev.shiftKey && ev.code === "KeyK") { ev.preventDefault(); openPalette(); }
    else if (ev.ctrlKey && !ev.shiftKey && ev.code === "KeyP") { ev.preventDefault(); openPalette("file "); }
    else if (ev.ctrlKey && ev.shiftKey && ev.code === "KeyF") { ev.preventDefault(); setExpMode("search"); }
    else if (ev.altKey && ev.shiftKey && /^Digit[1-9]$/.test(ev.code)) {
      ev.preventDefault();
      const idx = Number(ev.code.slice(5)) - 1;
      if (state.sessions[idx]) selectSession(state.sessions[idx].id);
    }
    else if (ev.altKey && !ev.shiftKey && /^Digit[1-9]$/.test(ev.code)) {
      const idx = Number(ev.code.slice(5)) - 1;
      const ids = allAgentIds();
      if (ids[idx]) {
        ev.preventDefault();
        switchAgent(ids[idx]);
      }
    }
    else if (ev.altKey && ev.code === "KeyS") { ev.preventDefault(); document.getElementById("btn-toggle-split").click(); }
  });

  document.getElementById("btn-palette").addEventListener("click", () => openPalette());
  document.getElementById("btn-open-ghostty").addEventListener("click", () => apiAction(`/api/open-ghostty?session=${state.activeSessionId}`, {}, "Ghostty not available"));
  document.getElementById("btn-copy-path").addEventListener("click", () => {
    if (state.selectedFile && navigator.clipboard) {
      navigator.clipboard.writeText(state.selectedFile).catch(() => {});
      const b = document.getElementById("btn-copy-path");
      b.textContent = "Copied!";
      setTimeout(() => { b.textContent = "Copy"; }, 1100);
    }
  });

  document.getElementById("agent-tabs").addEventListener("click", (ev) => {
    const rm = ev.target.closest("[data-rm-agent]");
    if (rm) {
      ev.stopPropagation();
      removeCustomAgent(rm.dataset.rmAgent);
      return;
    }
    const tab = ev.target.closest(".agent-tab[data-agent]");
    if (tab) switchAgent(tab.dataset.agent);
  });
  document.getElementById("btn-add-agent").addEventListener("click", openAgentModal);
  const agentModal = document.getElementById("agent-modal-overlay");
  document.getElementById("agent-modal-close").addEventListener("click", () => agentModal.classList.add("hidden"));
  agentModal.addEventListener("click", (ev) => { if (ev.target === agentModal) agentModal.classList.add("hidden"); });
  document.getElementById("agent-preset-list").addEventListener("click", (ev) => {
    const sw = ev.target.closest("[data-switch-preset]");
    if (sw) {
      agentModal.classList.add("hidden");
      switchAgent(sw.dataset.switchPreset);
      return;
    }
    const add = ev.target.closest("[data-add-preset]");
    if (add) {
      const p = (state.agentPresets || []).find((x) => x.id === add.dataset.addPreset);
      if (p) addCustomAgent({ id: p.id, label: p.label, command: p.command, color: p.color });
    }
  });
  document.getElementById("agent-add-btn").addEventListener("click", () => {
    const label = document.getElementById("agent-in-label").value.trim();
    const command = document.getElementById("agent-in-cmd").value.trim();
    if (!label || !command) { toast("Enter both a label and a CLI command"); return; }
    addCustomAgent({ label, command });
  });
  document.getElementById("agent-in-cmd").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") document.getElementById("agent-add-btn").click();
  });
  document.getElementById("btn-toggle-split").addEventListener("click", (ev) => {
    state.splitMode = !state.splitMode;
    ev.currentTarget.classList.toggle("active", state.splitMode);
    syncTerminals();
    saveLayout();
  });
  document.getElementById("btn-toggle-explorer").addEventListener("click", (ev) => {
    const pane = document.getElementById("explorer-pane");
    pane.classList.toggle("hidden");
    ev.currentTarget.classList.toggle("active", !pane.classList.contains("hidden"));
    saveLayout();
    setTimeout(() => fitVisibleTerminals(), 60);
  });
  document.getElementById("btn-toggle-right").addEventListener("click", (ev) => {
    const col = document.getElementById("right-col");
    col.classList.toggle("hidden");
    ev.currentTarget.classList.toggle("active", !col.classList.contains("hidden"));
    saveLayout();
    setTimeout(() => { fitVisibleTerminals(); drawCodeMap(); }, 60);
  });
  document.getElementById("btn-toggle-notify").addEventListener("click", (ev) => {
    ev.stopPropagation();
    const drawer = document.getElementById("notif-drawer");
    state.notifDrawerOpen = drawer.classList.contains("hidden");
    drawer.classList.toggle("hidden", !state.notifDrawerOpen);
    if (state.notifDrawerOpen) {
      state.unreadNotifs = 0;
      updateBellIcon();
      renderNotifDrawer();
    }
  });
  document.getElementById("btn-notif-mute").addEventListener("click", async (ev) => {
    ev.stopPropagation();
    const next = !state.notificationsEnabled;
    const res = await apiAction("/api/settings", { notifications_enabled: next }, "Failed to update notifications");
    if (res.ok) {
      state.notificationsEnabled = res.notifications_enabled;
      updateBellIcon();
      if (state.notificationsEnabled) playChime();
    }
  });
  document.getElementById("btn-notif-clear").addEventListener("click", async (ev) => {
    ev.stopPropagation();
    await apiPost("/api/notifications/clear", {});
    state.notifications = [];
    state.unreadNotifs = 0;
    updateBellIcon();
    renderNotifDrawer();
  });
  document.getElementById("notif-list").addEventListener("click", async (ev) => {
    const item = ev.target.closest(".notif-item");
    if (!item) return;
    document.getElementById("notif-drawer").classList.add("hidden");
    state.notifDrawerOpen = false;
    const sid = item.dataset.notifSid;
    if (sid && sid !== state.activeSessionId) await selectSession(sid);
    const p = item.dataset.notifPath;
    if (p) {
      setPovMode("diff");
      openFileInPov(p);
    } else if (item.dataset.notifKind === "git") {
      document.getElementById("right-col").classList.remove("hidden");
      setPovMode("git");
    }
  });
  document.addEventListener("click", (ev) => {
    if (!state.notifDrawerOpen) return;
    if (!ev.target.closest(".notif-wrap")) {
      document.getElementById("notif-drawer").classList.add("hidden");
      state.notifDrawerOpen = false;
    }
  });
  document.getElementById("btn-restart-agent").addEventListener("click", () => {
    for (const agent of visibleAgents()) getTermSlot(agent)?.restart();
  });
  document.getElementById("btn-redraw-agent").addEventListener("click", () => {
    for (const ag of visibleAgents()) {
      if (ag !== "shell") TERM_SLOTS[ag]?.redraw();
    }
  });
  document.getElementById("btn-follow-ai").addEventListener("click", (ev) => {
    state.followAI = !state.followAI;
    ev.currentTarget.classList.toggle("active", state.followAI);
    saveUiState(false);
    if (state.followAI) pollLatestFile(true);
  });

  document.getElementById("btn-mode-code").addEventListener("click", () => setPovMode("code"));
  document.getElementById("btn-mode-diff").addEventListener("click", () => setPovMode("diff"));
  document.getElementById("btn-mode-git").addEventListener("click", () => setPovMode("git"));
  document.getElementById("btn-mode-stats").addEventListener("click", () => setPovMode("stats"));
  document.getElementById("btn-mode-tokens").addEventListener("click", () => setPovMode("tokens"));
  document.getElementById("btn-mode-mcp").addEventListener("click", () => setPovMode("mcp"));
  document.getElementById("btn-mode-harness").addEventListener("click", () => setPovMode("harness"));
  document.getElementById("btn-mode-persyst").addEventListener("click", () => setPovMode("persyst"));

  document.getElementById("sf-persyst").addEventListener("click", () => {
    document.getElementById("right-col").classList.remove("hidden");
    document.getElementById("btn-toggle-right").classList.add("active");
    setPovMode("persyst");
  });

  document.getElementById("btn-file-mem").addEventListener("click", async () => {
    if (!state.selectedFile || !state.activeSessionId) {
      toast("Select a file first to inspect its memory history");
      return;
    }
    if (state.fileMemHistory && state.fileMemHistory.path === state.selectedFile) {
      state.fileMemHistory = null;
      renderPov();
      return;
    }
    try {
      const data = await apiGet(`/api/persyst/file-history?session=${state.activeSessionId}&path=${encodeURIComponent(state.selectedFile)}`);
      state.fileMemHistory = data;
      if (state.povMode !== "code" && state.povMode !== "diff") setPovMode("code");
      else renderPov();
    } catch (e) { toast(`File memory lookup failed: ${e.message}`); }
  });

  document.getElementById("hud-tok-wrap").addEventListener("click", () => {
    document.getElementById("right-col").classList.remove("hidden");
    document.getElementById("btn-toggle-right").classList.add("active");
    setPovMode("tokens");
  });
  document.getElementById("sf-mcp").addEventListener("click", () => {
    document.getElementById("right-col").classList.remove("hidden");
    document.getElementById("btn-toggle-right").classList.add("active");
    setPovMode("mcp");
  });

  document.getElementById("btn-map-files").addEventListener("click", () => setMapMode("files"));
  document.getElementById("btn-map-arch").addEventListener("click", () => setMapMode("arch"));
  document.getElementById("btn-map-architectures").addEventListener("click", () => setMapMode("architectures"));
  document.getElementById("btn-map-log").addEventListener("click", () => setMapMode("log"));

  // ── ROCK-SOLID DEBOUNCED TERMINAL FIT & RESPONSIVE LAYOUT CLAMPING ────
  let fitTimer = null;
  let isDraggingSplitter = false;
  function scheduleTerminalFit(immediate = false) {
    clearTimeout(fitTimer);
    if (immediate) {
      fitVisibleTerminals();
      return;
    }
    fitTimer = setTimeout(() => fitVisibleTerminals(), 140);
  }
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => scheduleTerminalFit(false)).catch(() => {});
  }

  function clampPaneWidths() {
    const totalW = window.innerWidth;
    const sb = document.getElementById("sidebar");
    const ex = document.getElementById("explorer-pane");
    const rc = document.getElementById("right-col");
    const minTerm = state.splitMode ? 420 : 280;
    const wSb = sb.classList.contains("hidden") ? 0 : sb.getBoundingClientRect().width;
    const wEx = ex.classList.contains("hidden") ? 0 : ex.getBoundingClientRect().width;
    const wRc = rc.classList.contains("hidden") ? 0 : rc.getBoundingClientRect().width;
    const budget = Math.max(200, totalW - minTerm - 12);
    const used = wSb + wEx + wRc;
    if (used > budget && used > 0) {
      const scale = budget / used;
      if (wSb) sb.style.width = `${Math.max(170, Math.floor(wSb * scale))}px`;
      if (wEx) ex.style.width = `${Math.max(150, Math.floor(wEx * scale))}px`;
      if (wRc) rc.style.width = `${Math.max(240, Math.floor(wRc * scale))}px`;
    }
    const pv = document.getElementById("aipov-pane");
    const colH = rc && !rc.classList.contains("hidden") ? rc.getBoundingClientRect().height : 0;
    if (pv && pv.style.height && colH > 280) {
      const curH = parseFloat(pv.style.height);
      if (Number.isFinite(curH)) {
        const clampedH = Math.max(130, Math.min(colH - 140, curH));
        if (Math.abs(clampedH - curH) > 1) pv.style.height = `${Math.round(clampedH)}px`;
      }
    }
  }

  // Observe real container dimension changes for both terminal hosts & graph wrap
  const ro = new ResizeObserver(() => {
    if (!isDraggingSplitter) scheduleTerminalFit(false);
    drawCodeMap();
  });
  ro.observe(document.getElementById("slot-primary"));
  ro.observe(document.getElementById("slot-secondary"));
  ro.observe(document.getElementById("map-canvas-wrap"));

  // Splitters (cleanly clamped against remaining terminal space + debounced PTY resize)
  document.querySelectorAll(".splitter").forEach((sp) => {
    sp.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
      isDraggingSplitter = true;
      sp.classList.add("dragging");
      const target = document.getElementById(sp.dataset.left);
      const isRight = sp.dataset.side === "right";
      const startX = ev.clientX, startW = target.getBoundingClientRect().width;
      const minW = target.id === "right-col" ? 240 : (target.id === "sidebar" ? 170 : 150);
      const maxW = Math.min(640, Math.max(minW, window.innerWidth - 460));
      const onMove = (e) => {
        const nw = Math.max(minW, Math.min(maxW, isRight ? startW - (e.clientX - startX) : startW + (e.clientX - startX)));
        target.style.width = `${nw}px`;
        clampPaneWidths();
        drawCodeMap();
      };
      const onUp = () => {
        isDraggingSplitter = false;
        sp.classList.remove("dragging");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        scheduleTerminalFit(true);
        drawCodeMap();
        saveLayout();
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  });

  document.getElementById("right-splitter").addEventListener("mousedown", (ev) => {
    ev.preventDefault();
    const sp = ev.currentTarget;
    sp.classList.add("dragging");
    const topPane = document.getElementById("aipov-pane");
    const colH = document.getElementById("right-col").getBoundingClientRect().height;
    const startY = ev.clientY, startH = topPane.getBoundingClientRect().height;
    const onMove = (e) => {
      topPane.style.flex = "none";
      topPane.style.height = `${Math.max(130, Math.min(colH - 140, startH + (e.clientY - startY)))}px`;
      drawCodeMap();
    };
    const onUp = () => {
      sp.classList.remove("dragging");
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      drawCodeMap();
      saveLayout();
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });

  // New session modal
  const modal = document.getElementById("modal-overlay");
  const pathInput = document.getElementById("modal-path-input");
  async function openNewModal() {
    modal.classList.remove("hidden");
    pathInput.value = "";
    pathInput.focus();
    const data = await apiGet("/api/browse-dirs");
    document.getElementById("modal-dir-list").innerHTML = (data.dirs || []).map((d) => `
      <div class="dir-item" data-pick="${escHtml(d.path)}">
        <span>${escHtml(d.label)}</span>
        ${d.is_git ? '<span class="dir-git">GIT</span>' : ""}
      </div>`).join("");
  }
  async function addProject(p) {
    if (!p || !p.trim()) return;
    const res = await apiPost("/api/sessions", { path: p.trim() });
    if (res.session) {
      modal.classList.add("hidden");
      await refreshSessions();
      await selectSession(res.session.id);
    } else if (res.error) {
      pathInput.style.borderColor = "var(--red)";
      toast(res.error);
    }
  }
  document.getElementById("btn-new-session").addEventListener("click", openNewModal);
  document.getElementById("modal-close").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (ev) => { if (ev.target === modal) modal.classList.add("hidden"); });
  document.getElementById("modal-open-btn").addEventListener("click", () => addProject(pathInput.value));
  pathInput.addEventListener("keydown", (ev) => { if (ev.key === "Enter") addProject(pathInput.value); });
  document.getElementById("modal-dir-list").addEventListener("click", (ev) => {
    const it = ev.target.closest("[data-pick]");
    if (it) addProject(it.dataset.pick);
  });

  // Lifecycle
  async function refreshSessions() {
    try {
      const data = await apiGet("/api/sessions");
      state.sessions = data.sessions || [];
      const prevSid = state.activeSessionId;
      if (!state.activeSessionId || !state.sessions.some((s) => s.id === state.activeSessionId)) {
        state.activeSessionId = state.sessions[0]?.id || null;
      }
      if (state.activeSessionId !== prevSid) {
        disconnectAllTerminals();
        syncTerminals();
      }
      renderSessions();
    } catch (_) {}
  }

  window.addEventListener("resize", () => {
    clampPaneWidths();
    scheduleTerminalFit(false);
    drawCodeMap();
  });

  // ── REAL-TIME LIVE PUSH BUS (/ws/live) ─────────────────────────────────
  let liveWs = null;
  let liveReconnectTimer = null;

  function connectLiveBus() {
    if (liveWs && (liveWs.readyState === WebSocket.OPEN || liveWs.readyState === WebSocket.CONNECTING)) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const tq = MC_TOKEN ? `?token=${encodeURIComponent(MC_TOKEN)}` : "";
    const ws = new WebSocket(`${proto}://${location.host}/ws/live${tq}`);
    liveWs = ws;

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (!msg || !msg.type) return;

      if (msg.type === "hello") {
        if (typeof msg.notifications_enabled === "boolean") state.notificationsEnabled = msg.notifications_enabled;
        if (Array.isArray(msg.notifications)) {
          state.notifications = msg.notifications;
          if (msg.notifications[0]?.seq) state.lastNotifSeq = Math.max(state.lastNotifSeq, msg.notifications[0].seq);
          else if (state.lastNotifSeq < 0) state.lastNotifSeq = 0;
        }
        updateBellIcon();
        renderNotifDrawer();
        return;
      }

      if (msg.type === "notify" && msg.notification) {
        handleIncomingNotification(msg.notification, true);
        return;
      }

      if (msg.type === "agents_update") {
        if (Array.isArray(msg.custom)) state.customAgents = msg.custom;
        if (Array.isArray(msg.presets)) state.agentPresets = msg.presets;
        renderAgentTabs();
        if (!document.getElementById("agent-modal-overlay")?.classList.contains("hidden")) {
          renderAgentModal();
        }
        return;
      }

      if (msg.type === "agent_status") {
        const s = state.sessions.find((x) => x.id === msg.session_id);
        if (s && s.agents) {
          const prevSt = s.agents[msg.agent];
          s.agents[msg.agent] = msg.status;
          renderSessions();
          if (prevSt !== msg.status && msg.session_id === state.activeSessionId && state.povMode === "code" && state.fileCache?.diff) {
            scheduleBackgroundPovRender();
          }
        }
        return;
      }

      if (msg.type === "event" && msg.session_id === state.activeSessionId && msg.event) {
        state.events.unshift(msg.event);
        if (state.events.length > 80) state.events = state.events.slice(0, 80);
        if (state.mapMode === "log") renderLogView();
        renderSessions();
        updateStatusFooter();
        return;
      }

      if (msg.type === "git_update") {
        const s = state.sessions.find((x) => x.id === msg.session_id);
        if (s) {
          s.branch = msg.branch;
          s.in_git = msg.in_git;
          s.changed = msg.changed;
          s.ins = msg.ins;
          s.dels = msg.dels;
          s.statuses = msg.statuses || {};
          renderSessions();
          updateStatusFooter();
        }
        if (msg.session_id === state.activeSessionId) {
          state.gitStatuses = msg.statuses || {};
          renderPovTabs();
          refreshTree();
          refreshGraph();
          if (state.mapMode === "architectures") refreshArchitectures();
          if (state.povMode === "git") refreshGitPanel();
          if (state.followAI) {
            pollLatestFile(false);
          } else if (state.selectedFile && (state.povMode === "code" || state.povMode === "diff")) {
            // Live hot-reload the currently viewed file & git gutter markers even when Follow is OFF!
            openFileInPov(state.selectedFile, null, true);
          }
        }
        return;
      }

      if (msg.type === "persyst_update") {
        if (!msg.session_id || msg.session_id === state.activeSessionId) {
          refreshPersyst(state.povMode === "persyst");
        }
        return;
      }

      if (msg.type === "localhost_update") {
        refreshLocalhost();
        if (state.mapMode === "architectures") refreshArchitectures();
      }
    };

    ws.onclose = () => {
      if (liveWs === ws) liveWs = null;
      clearTimeout(liveReconnectTimer);
      liveReconnectTimer = setTimeout(connectLiveBus, 2000);
    };
  }

  async function boot() {
    restoreLayout();
    updateClock();
    setInterval(updateClock, 1000);
    await Promise.all([loadUiState(), refreshAgents(), refreshSessions(), refreshMacros()]);

    // Restore last active session if present and saved
    const savedActivePath = state.uiState?.active_path;
    if (savedActivePath) {
      const match = state.sessions.find((s) => s.path === savedActivePath);
      if (match && match.id !== state.activeSessionId) {
        state.activeSessionId = match.id;
        renderSessions();
      }
    }

    // Restore saved open tabs, expanded folders, and selected file for active workspace
    const curSess = activeSessionObj();
    const restoredWs = curSess?.path ? restoreWorkspaceState(curSess.path) : false;

    // Apply saved Explorer, POV, and Radar tab modes cleanly without double-fetching
    setExpMode(state.expMode, false);
    document.getElementById("btn-map-files")?.classList.toggle("active", state.mapMode === "files");
    document.getElementById("btn-map-arch")?.classList.toggle("active", state.mapMode === "arch");
    document.getElementById("btn-map-architectures")?.classList.toggle("active", state.mapMode === "architectures");
    document.getElementById("btn-map-log")?.classList.toggle("active", state.mapMode === "log");
    document.getElementById("map-canvas-wrap")?.classList.toggle("hidden", state.mapMode !== "files");
    document.getElementById("arch-view")?.classList.toggle("hidden", state.mapMode !== "arch");
    document.getElementById("architectures-view")?.classList.toggle("hidden", state.mapMode !== "architectures");
    document.getElementById("log-view")?.classList.toggle("hidden", state.mapMode !== "log");
    for (const m of ["code", "diff", "git", "stats", "tokens", "mcp", "harness", "persyst"]) {
      document.getElementById(`btn-mode-${m}`)?.classList.toggle("active", m === state.povMode);
    }

    syncTerminals();
    connectLiveBus();

    const bootJobs = [
      refreshTelemetry(),
      refreshTree(),
      refreshGraph(),
      refreshTasks(),
      refreshLocalhost(),
      refreshEvents(),
      refreshTokens(),
      refreshMcp(),
      refreshHarness(),
      refreshPersyst(state.povMode === "persyst"),
    ];
    if (state.mapMode === "architectures") bootJobs.push(refreshArchitectures());
    if (state.povMode === "git") bootJobs.push(refreshGitPanel());
    if (state.povMode === "stats") bootJobs.push(refreshStatsPanel());
    if (restoredWs && state.selectedFile) bootJobs.push(openFileInPov(state.selectedFile, null, false));
    else bootJobs.push(pollLatestFile(true));
    await Promise.all(bootJobs);

    if (state.mapMode === "arch") renderArchView();
    else if (state.mapMode === "log") renderLogView();
    else if (state.mapMode === "architectures") renderArchitecturesView();
    if (!["code", "diff"].includes(state.povMode)) renderPov();
    renderPovTabs();

    // Restore scroll position for code/diff view if saved
    const savedScroll = curSess?.path ? state.uiState?.workspaces?.[curSess.path]?.povScrollTop : 0;
    if (savedScroll && (state.povMode === "code" || state.povMode === "diff")) {
      const viewer = document.getElementById("pov-viewer");
      if (viewer) viewer.scrollTop = savedScroll;
    }

    state.uiStateLoaded = true;
    saveUiState(false);

    setInterval(() => { if (!document.hidden) refreshTelemetry(); }, 2500);
    setInterval(() => { if (!document.hidden) refreshSessions(); }, 3500);
    setInterval(() => {
      if (document.hidden) return;
      if (state.followAI) pollLatestFile(false);
      else if (state.selectedFile && (state.povMode === "code" || state.povMode === "diff")) {
        openFileInPov(state.selectedFile, null, true);
      }
    }, 3000);
    setInterval(() => { if (!document.hidden) refreshLocalhost(); }, 5000);
    setInterval(() => { if (!document.hidden) refreshTokens(); }, 4500);
    setInterval(() => { if (!document.hidden && (state.povMode === "harness" || state.harnessData?.loop?.running)) refreshHarness(); }, 2500);
    setInterval(() => { if (!document.hidden && state.povMode === "mcp") refreshMcp(); }, 12000);
    setInterval(() => { if (!document.hidden) { refreshTree(); refreshGraph(); if (state.povMode === "git") refreshGitPanel(); } }, 7000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) {
        refreshTelemetry();
        refreshSessions();
        if (state.mapMode === "files") wakePhysics(0.2);
      }
    });
  }

  // ── V3 EXTREME: STATUS FOOTER, FONT ZOOM, MAP FULLSCREEN, PERSISTENCE ──
  function updateStatusFooter(tel = null) {
    const cur = state.sessions.find((s) => s.id === state.activeSessionId);
    if (cur) {
      document.getElementById("sf-repo").textContent = cur.short_path || cur.name;
      document.getElementById("sf-branch").textContent = cur.branch ? `⎇ ${cur.branch}` : "no git";
      document.getElementById("sf-diff").innerHTML =
        (cur.ins || cur.dels) ? `<span class="ins">+${cur.ins}</span><span class="del">-${cur.dels}</span>` : "";
    }
    if (tel && tel.active_ptys != null) {
      document.getElementById("sf-ptys").textContent = `${tel.active_ptys} PTY${tel.active_ptys === 1 ? "" : "s"}`;
    }
    if (state.fileCache) {
      const ext = (state.fileCache.ext || "").replace(".", "").toUpperCase() || "TEXT";
      document.getElementById("sf-lang").textContent = ext;
    }
    const latestEv = state.events[0];
    document.getElementById("sf-ticker").textContent = latestEv ? `[${latestEv.ts}] ${latestEv.kind.toUpperCase()} · ${latestEv.msg}` : "";
  }

  document.getElementById("sf-ticker").addEventListener("click", () => {
    document.getElementById("right-col").classList.remove("hidden");
    setMapMode("log");
  });

  // Fullscreen toggle for Code Map
  const mapPaneEl = document.getElementById("codemap-pane");
  const expandBtn = document.getElementById("btn-map-expand");
  function toggleMapExpand(force = null) {
    const next = force !== null ? force : !mapPaneEl.classList.contains("map-expanded");
    mapPaneEl.classList.toggle("map-expanded", next);
    expandBtn.textContent = next ? "✕" : "⛶";
    setTimeout(() => { layoutGraph(); fitGraphToView(); }, 50);
  }
  expandBtn.addEventListener("click", () => toggleMapExpand());
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if (mapPaneEl.classList.contains("map-expanded")) toggleMapExpand(false);
      document.getElementById("agent-modal-overlay")?.classList.add("hidden");
    }
  });

  // Font zoom A- / A+ (persisted in backend ui_state + localStorage)
  let uiFontSize = Number(localStorage.getItem("mc_font_size") || 13);
  function applyFontSize(sz, persist = true) {
    uiFontSize = Math.max(10, Math.min(18, sz));
    try { localStorage.setItem("mc_font_size", String(uiFontSize)); } catch (_) {}
    for (const slot of Object.values(TERM_SLOTS)) slot.term.options.fontSize = uiFontSize;
    document.getElementById("pov-viewer").style.fontSize = `${Math.max(10, uiFontSize - 1.5)}px`;
    scheduleTerminalFit(true);
    if (persist) saveUiState(false);
  }
  document.getElementById("btn-font-dec").addEventListener("click", () => applyFontSize(uiFontSize - 1));
  document.getElementById("btn-font-inc").addEventListener("click", () => applyFontSize(uiFontSize + 1));

  // Hook status footer updates into telemetry / sessions / events

  const _origRenderSessions = renderSessions;
  renderSessions = function() { _origRenderSessions(); updateStatusFooter(); };
  const _origRenderPov = renderPov;
  renderPov = function() { _origRenderPov(); updateStatusFooter(); };
  const _origRefreshEvents = refreshEvents;
  refreshEvents = async function() { await _origRefreshEvents(); updateStatusFooter(); };

  // Restore saved font size on boot
  applyFontSize(uiFontSize, false);

  boot();
})();
