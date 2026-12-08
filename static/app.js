/* Mission Control v2 — Hyper-Nerdy Dev Telemetry & Multi-Agent Cockpit */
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
    povMode: "code", // code | diff | git | stats
    mapMode: "files", // files | arch | log
    expMode: "files", // files | search
    selectedFile: null,
    highlightLine: null,
    lastFileMtime: 0,
    openDirs: new Set(),
    treeData: null,
    flatFiles: [],
    graphData: { nodes: [], edges: [], arch: [], total_files: 0 },
    fileCache: null,
    gitData: null,
    statsData: null,
    tasks: [],
    events: [],
    commitPreview: null,
  };

  // ── HELPERS ────────────────────────────────────────────────────────────
  async function apiGet(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return r.json();
  }
  async function apiPost(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    return r.json();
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
      if (typeof updateStatusFooter === "function") updateStatusFooter(t);
    } catch (_) {}
  }

  // ── XTERM PTY SLOTS ────────────────────────────────────────────────────
  class TermSlot {
    constructor(hostEl) {
      this.hostEl = hostEl;
      this.term = new window.Terminal({
        fontFamily: '"JetBrainsMono Nerd Font", "JetBrains Mono", monospace',
        fontSize: 13, lineHeight: 1.18, cursorBlink: true, cursorStyle: "bar",
        scrollback: 10000, theme: XTERM_THEME,
      });
      this.fitAddon = new window.FitAddon.FitAddon();
      this.term.loadAddon(this.fitAddon);
      if (window.WebLinksAddon?.WebLinksAddon) {
        this.term.loadAddon(new window.WebLinksAddon.WebLinksAddon());
      }
      this.term.open(hostEl);
      this.ws = null;
      this.key = null;

      this.term.onData((data) => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(data);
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
        if (ev.type === "keydown" && ev.altKey && ["Digit1","Digit2","Digit3","KeyS"].includes(ev.code)) {
          return false;
        }
        return true;
      });
    }

    connect(sessionId, agent) {
      const nextKey = `${sessionId}:${agent}`;
      if (this.key === nextKey && this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.fit();
        return;
      }
      this.disconnect();
      this.key = nextKey;
      this.term.reset();
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws/pty/${sessionId}/${agent}`);
      this.ws = ws;
      ws.onopen = () => { this.fit(); this.sendResize(); };
      ws.onmessage = (ev) => { if (typeof ev.data === "string") this.term.write(ev.data); };
      ws.onclose = () => { if (this.ws === ws) this.ws = null; };
    }

    restart() {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.term.reset();
        this.ws.send("\x00" + JSON.stringify({ type: "restart" }));
        setTimeout(() => this.sendResize(), 150);
      } else if (this.key) {
        const [sid, ag] = this.key.split(":");
        this.key = null;
        this.connect(sid, ag);
      }
    }

    disconnect() {
      if (this.ws) { try { this.ws.close(); } catch (_) {} this.ws = null; }
      this.key = null;
    }

    fit() {
      if (this.hostEl.offsetWidth < 40 || this.hostEl.offsetHeight < 40) return;
      try { this.fitAddon.fit(); this.sendResize(); } catch (_) {}
    }

    sendResize() {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send("\x00" + JSON.stringify({ type: "resize", cols: this.term.cols, rows: this.term.rows }));
      }
    }
  }

  const primaryTerm = new TermSlot(document.getElementById("xterm-primary"));
  const secondaryTerm = new TermSlot(document.getElementById("xterm-secondary"));

  function syncTerminals() {
    if (!state.activeSessionId) return;
    const grid = document.getElementById("term-grid");
    const slot2 = document.getElementById("slot-secondary");
    const lbl1 = document.getElementById("slot-primary-label");
    document.querySelectorAll(".agent-tab").forEach((b) =>
      b.classList.toggle("active", !state.splitMode && b.dataset.agent === state.activeAgent)
    );

    if (state.splitMode) {
      grid.classList.remove("single");
      grid.classList.add("split");
      slot2.classList.remove("hidden");
      lbl1.textContent = "⚡ ANTIGRAVITY (agy)";
      primaryTerm.connect(state.activeSessionId, "agy");
      secondaryTerm.connect(state.activeSessionId, "opencode");
    } else {
      grid.classList.add("single");
      grid.classList.remove("split");
      slot2.classList.add("hidden");
      secondaryTerm.disconnect();
      primaryTerm.connect(state.activeSessionId, state.activeAgent);
    }
    requestAnimationFrame(() => {
      primaryTerm.fit();
      if (state.splitMode) secondaryTerm.fit();
    });
  }

  function switchAgent(agent) {
    state.splitMode = false;
    document.getElementById("btn-toggle-split").classList.remove("active");
    state.activeAgent = agent;
    syncTerminals();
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
    await apiPost(`/api/send-input?session=${state.activeSessionId}`, { agent: "shell", text: cmd + "\r" });
    refreshEvents();
  }

  document.getElementById("tasks-bar").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-task-cmd]");
    if (btn) runInShell(btn.dataset.taskCmd);
  });

  document.querySelectorAll("[data-macro]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeSessionId) return;
      const targetAgent = state.activeAgent === "shell" ? "agy" : state.activeAgent;
      if (state.activeAgent === "shell") switchAgent(targetAgent);
      await apiPost(`/api/send-input?session=${state.activeSessionId}`, {
        agent: targetAgent,
        text: btn.dataset.macro + "\r",
      });
      refreshEvents();
    });
  });

  // ── SESSIONS SIDEBAR ───────────────────────────────────────────────────
  function renderSessions() {
    const list = document.getElementById("sessions-list");
    document.getElementById("session-count").textContent = String(state.sessions.length);

    list.innerHTML = state.sessions.map((s) => {
      const isAct = s.id === state.activeSessionId;
      const agySt = s.agents?.agy || "stopped";
      const ocSt = s.agents?.opencode || "stopped";
      const diffHtml = s.in_git && (s.ins || s.dels)
        ? `<span class="sc-diff"><span class="ins">+${s.ins}</span><span class="del">-${s.dels}</span></span>`
        : (s.changed ? `<span class="sc-diff" style="color:var(--gold)">${s.changed} mod</span>` : "");
      const closeBtn = state.sessions.length > 1
        ? `<button class="sc-close" data-del="${s.id}" title="Close session">✕</button>` : "";
      return `
        <div class="session-card ${isAct ? "active" : ""}" data-sid="${s.id}">
          <div class="sc-top">
            <span class="sc-name">${escHtml(s.name)}</span>
            ${closeBtn}
          </div>
          <div class="sc-path">${escHtml(s.short_path)}</div>
          <div class="sc-meta">
            <span class="sc-branch">${s.branch ? "⎇ " + escHtml(s.branch) : "local"}</span>
            ${diffHtml}
          </div>
          <div class="sc-agents">
            <span class="agent-badge ${agySt}">⚡ agy·${agySt === "working" ? "live" : agySt}</span>
            <span class="agent-badge ${ocSt}">◆ oc·${ocSt === "working" ? "live" : ocSt}</span>
          </div>
        </div>`;
    }).join("");

    const cur = state.sessions.find((x) => x.id === state.activeSessionId);
    if (cur) {
      for (const ag of ["agy", "opencode", "shell"]) {
        const dot = document.getElementById(`dot-${ag}`);
        if (dot) dot.className = `dot ${cur.agents?.[ag] || ""}`;
      }
      document.getElementById("active-branch-pill").textContent = cur.branch ? `⎇ ${cur.branch}` : cur.name;
    }
  }

  async function selectSession(sid) {
    if (!sid || sid === state.activeSessionId) return;
    state.activeSessionId = sid;
    state.selectedFile = null;
    state.commitPreview = null;
    state.openDirs.clear();
    mapCollapsed.clear();
    lastGraphSig = "";
    renderSessions();
    syncTerminals();
    await Promise.all([refreshTree(), refreshGraph(), refreshTasks(), refreshEvents(), pollLatestFile(true)]);
    if (state.povMode === "git") refreshGitPanel();
    if (state.povMode === "stats") refreshStatsPanel();
  }

  document.getElementById("sessions-list").addEventListener("click", async (ev) => {
    const delBtn = ev.target.closest("[data-del]");
    if (delBtn) {
      ev.stopPropagation();
      await fetch(`/api/sessions/${delBtn.dataset.del}`, { method: "DELETE" });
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
    if (openBtn) { apiPost("/api/open-url", { url: openBtn.dataset.url }); return; }
    const killBtn = ev.target.closest("[data-kill-pid]");
    if (killBtn) {
      await apiPost("/api/kill-port", { pid: Number(killBtn.dataset.killPid) });
      setTimeout(() => { refreshLocalhost(); refreshEvents(); }, 400);
    }
  });

  // ── EXPLORER + RIPGREP SEARCH ──────────────────────────────────────────
  function fileIcon(name) {
    const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
    const map = {
      ts: ["TS", "#56d4ff"], tsx: ["TS", "#56d4ff"], js: ["JS", "#e0af68"], jsx: ["JS", "#e0af68"],
      py: ["PY", "#7aa2f7"], html: ["<>", "#f7768e"], css: ["#", "#bb9af7"], json: ["{}", "#e0af68"],
      md: ["MD", "#9ece6a"], mdc: ["MD", "#9ece6a"], sql: ["DB", "#56d4ff"], rs: ["RS", "#ff9e64"],
      go: ["GO", "#56d4ff"], sh: ["$", "#9ece6a"], yml: ["CF", "#bb9af7"], yaml: ["CF", "#bb9af7"],
      toml: ["CF", "#bb9af7"],
    };
    const [glyph, color] = map[ext] || ["·", "#565f89"];
    return `<span class="tree-ico" style="color:${color};font-family:var(--font-mono);font-size:9px;font-weight:700;width:14px;text-align:center">${escHtml(glyph)}</span>`;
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
      state.treeData = data;
      state.flatFiles = flattenFiles(data.tree || [], []);
      document.getElementById("explorer-root").textContent = data.root || "";
      document.getElementById("explorer-stats").innerHTML =
        (data.ins || data.dels) ? `<span class="ins">+${data.ins}</span><span class="del">-${data.dels}</span>` : "";
      if (state.openDirs.size === 0 && data.tree) {
        for (const n of data.tree) {
          if (n.type === "dir" && n.mod_count > 0) state.openDirs.add(n.path);
        }
      }
      document.getElementById("file-tree").innerHTML = renderTreeNodes(data.tree || [], 0);
    } catch (_) {}
  }

  document.getElementById("file-tree").addEventListener("click", (ev) => {
    const dirRow = ev.target.closest("[data-dir]");
    if (dirRow) {
      const d = dirRow.dataset.dir;
      if (state.openDirs.has(d)) state.openDirs.delete(d);
      else state.openDirs.add(d);
      document.getElementById("file-tree").innerHTML = renderTreeNodes(state.treeData?.tree || [], 0);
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

  function setExpMode(mode) {
    state.expMode = mode;
    document.getElementById("btn-exp-files").classList.toggle("active", mode === "files");
    document.getElementById("btn-exp-search").classList.toggle("active", mode === "search");
    document.getElementById("exp-files-view").classList.toggle("hidden", mode !== "files");
    document.getElementById("exp-search-view").classList.toggle("hidden", mode !== "search");
    if (mode === "search") {
      document.getElementById("explorer-pane").classList.remove("hidden");
      document.getElementById("rg-input").focus();
    }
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

  function setPovMode(mode) {
    state.povMode = mode;
    state.commitPreview = null;
    for (const m of ["code", "diff", "git", "stats"]) {
      document.getElementById(`btn-mode-${m}`).classList.toggle("active", m === mode);
    }
    if (mode === "git") refreshGitPanel();
    else if (mode === "stats") refreshStatsPanel();
    else renderPov();
  }

  async function refreshGitPanel() {
    if (!state.activeSessionId) return;
    state.gitData = await apiGet(`/api/git?session=${state.activeSessionId}`);
    if (state.povMode === "git") renderPov();
  }

  async function refreshStatsPanel() {
    if (!state.activeSessionId) return;
    state.statsData = await apiGet(`/api/stats?session=${state.activeSessionId}`);
    if (state.povMode === "stats") renderPov();
  }

  function renderPov() {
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

      viewer.innerHTML = `
        <div class="git-panel">
          <div class="git-commit-box">
            <input id="git-commit-msg" type="text" placeholder="Commit message…" spellcheck="false" />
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

    const f = state.fileCache;
    if (!f) {
      viewer.innerHTML = `<div class="diff-empty">Waiting for agent file activity — click any file in Explorer, Search, or Code Map.</div>`;
      return;
    }

    document.getElementById("pov-filename").textContent = f.name;
    document.getElementById("pov-path").textContent = f.path;
    const badge = f.status ? `[${f.status === "??" ? "NEW" : f.status}] ` : "";
    document.getElementById("pov-meta").textContent = `${badge}${fmtAgo(f.mtime)}`;

    if (state.povMode === "diff") {
      if (!f.diff || !f.diff.trim()) {
        viewer.innerHTML = `<div class="diff-empty">No unstaged/staged git diff for <b>${escHtml(f.path)}</b>.</div>`;
        return;
      }
      viewer.innerHTML = renderDiffHtml(f.diff);
      return;
    }

    const lines = f.content.split("\n").slice(0, 700);
    viewer.innerHTML = lines.map((l, i) => {
      const ln = i + 1;
      const hl = state.highlightLine === ln ? "hl-line" : "";
      return `<div class="code-line ${hl}" data-ln="${ln}"><span class="code-ln">${ln}</span><span class="code-txt">${highlightLine(l, f.ext)}</span></div>`;
    }).join("");

    if (state.highlightLine) {
      const target = viewer.querySelector(`[data-ln="${state.highlightLine}"]`);
      if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }

  document.getElementById("pov-viewer").addEventListener("click", async (ev) => {
    if (ev.target.id === "btn-back-git") {
      state.commitPreview = null;
      renderPov();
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
      const res = await apiPost(`/api/git/action?session=${state.activeSessionId}`, {
        action: actBtn.dataset.gitAct,
        path: actBtn.dataset.gitPath || "",
      });
      if (res.ok) {
        await Promise.all([refreshGitPanel(), refreshTree(), refreshSessions(), refreshEvents()]);
      }
      return;
    }
    if (ev.target.id === "btn-git-commit") {
      const inp = document.getElementById("git-commit-msg");
      const msg = inp ? inp.value.trim() : "";
      if (!msg) return;
      const res = await apiPost(`/api/git/action?session=${state.activeSessionId}`, { action: "commit", message: msg });
      if (res.ok) {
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
    }
  });

  async function openFileInPov(relPath, line = null) {
    if (!state.activeSessionId || !relPath) return;
    state.selectedFile = relPath;
    state.highlightLine = line;
    try {
      const f = await apiGet(`/api/file?session=${state.activeSessionId}&path=${encodeURIComponent(relPath)}`);
      state.fileCache = f;
      state.lastFileMtime = f.mtime || 0;
      if (state.povMode === "code" || state.povMode === "diff") renderPov();
      if (state.treeData) document.getElementById("file-tree").innerHTML = renderTreeNodes(state.treeData.tree || [], 0);
      drawCodeMap();
    } catch (_) {}
  }

  async function pollLatestFile(force = false) {
    if (!state.activeSessionId) return;
    if (!state.followAI && !force) return;
    try {
      const res = await apiGet(`/api/latest?session=${state.activeSessionId}`);
      if (!res.file) return;
      if (force || res.file !== state.selectedFile || Math.abs((res.mtime || 0) - state.lastFileMtime) > 0.5) {
        await openFileInPov(res.file);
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

  function tickPhysics() {
    simRaf = null;
    if (state.mapMode !== "files") return;
    const avgMotion = stepPhysics();
    drawCodeMap();
    const hasRecent = mapNodes.some((n) => n.recent);
    if (mapDragNode || mapHover || hasRecent || avgMotion > 0.06 || simEnergy > 0.04) {
      simEnergy *= 0.94;
      simRaf = requestAnimationFrame(tickPhysics);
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

    function renderArchView() {
    const el = document.getElementById("arch-view");
    const layers = state.graphData.arch || [];
    if (!layers.length) { el.innerHTML = `<div class="diff-empty">No source layers detected yet.</div>`; return; }
    el.innerHTML = layers.map((ly, idx) => `
      <div class="arch-card ${ly.mod_count ? "active-mod" : ""}">
        <div class="arch-head">
          <span class="arch-layer">${escHtml(ly.layer)} · ${ly.count}</span>
          <span class="arch-sub">${ly.mod_count ? `<b style="color:var(--gold)">${ly.mod_count} mod</b>` : escHtml(ly.subtitle)}</span>
        </div>
        <div class="arch-chips">${ly.samples.map((p) => `<span class="arch-chip" data-arch-file="${escHtml(p)}">${escHtml(p.split("/").slice(-2).join("/"))}</span>`).join("")}</div>
      </div>${idx < layers.length - 1 ? '<div class="arch-arrow">↓</div>' : ""}`).join("");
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

  function setMapMode(mode) {
    state.mapMode = mode;
    document.getElementById("btn-map-files").classList.toggle("active", mode === "files");
    document.getElementById("btn-map-arch").classList.toggle("active", mode === "arch");
    document.getElementById("btn-map-log").classList.toggle("active", mode === "log");
    document.getElementById("map-canvas-wrap").classList.toggle("hidden", mode !== "files");
    document.getElementById("arch-view").classList.toggle("hidden", mode !== "arch");
    document.getElementById("log-view").classList.toggle("hidden", mode !== "log");
    if (mode === "files") { layoutGraph(); drawCodeMap(); }
    else if (mode === "arch") renderArchView();
    else renderLogView();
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
      { cat: "VIEW", title: "Radar: Interactive Code Map", kbd: "", run: () => setMapMode("files") },
      { cat: "VIEW", title: "Radar: Architecture Stack", kbd: "", run: () => setMapMode("arch") },
      { cat: "VIEW", title: "Radar: Live Event Timeline Log", kbd: "", run: () => setMapMode("log") },
      { cat: "SEARCH", title: "Ripgrep Full-Repo Code Search", kbd: "Ctrl+Shift+F", run: () => setExpMode("search") },
      { cat: "TERM", title: "Open Native Ghostty in Repo", kbd: "", run: () => apiPost(`/api/open-ghostty?session=${state.activeSessionId}`) },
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
    const q = palInput.value.trim().toLowerCase();
    const all = buildPaletteItems();
    palItems = q ? all.filter((it) => it.title.toLowerCase().includes(q) || it.cat.toLowerCase().includes(q)).slice(0, 30) : all.slice(0, 20);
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
    else if (ev.altKey && ev.code === "Digit1") { ev.preventDefault(); switchAgent("agy"); }
    else if (ev.altKey && ev.code === "Digit2") { ev.preventDefault(); switchAgent("opencode"); }
    else if (ev.altKey && ev.code === "Digit3") { ev.preventDefault(); switchAgent("shell"); }
    else if (ev.altKey && ev.code === "KeyS") { ev.preventDefault(); document.getElementById("btn-toggle-split").click(); }
  });

  document.getElementById("btn-palette").addEventListener("click", () => openPalette());
  document.getElementById("btn-open-ghostty").addEventListener("click", () => apiPost(`/api/open-ghostty?session=${state.activeSessionId}`));
  document.getElementById("btn-copy-path").addEventListener("click", () => {
    if (state.selectedFile && navigator.clipboard) {
      navigator.clipboard.writeText(state.selectedFile).catch(() => {});
      const b = document.getElementById("btn-copy-path");
      b.textContent = "Copied!";
      setTimeout(() => { b.textContent = "Copy"; }, 1100);
    }
  });

  document.querySelectorAll(".agent-tab").forEach((btn) => btn.addEventListener("click", () => switchAgent(btn.dataset.agent)));
  document.getElementById("btn-toggle-split").addEventListener("click", (ev) => {
    state.splitMode = !state.splitMode;
    ev.currentTarget.classList.toggle("active", state.splitMode);
    syncTerminals();
  });
  document.getElementById("btn-toggle-explorer").addEventListener("click", (ev) => {
    const pane = document.getElementById("explorer-pane");
    pane.classList.toggle("hidden");
    ev.currentTarget.classList.toggle("active", !pane.classList.contains("hidden"));
    setTimeout(() => { primaryTerm.fit(); if (state.splitMode) secondaryTerm.fit(); }, 60);
  });
  document.getElementById("btn-toggle-right").addEventListener("click", (ev) => {
    const col = document.getElementById("right-col");
    col.classList.toggle("hidden");
    ev.currentTarget.classList.toggle("active", !col.classList.contains("hidden"));
    setTimeout(() => { primaryTerm.fit(); if (state.splitMode) secondaryTerm.fit(); drawCodeMap(); }, 60);
  });
  document.getElementById("btn-restart-agent").addEventListener("click", () => {
    primaryTerm.restart();
    if (state.splitMode) secondaryTerm.restart();
  });
  document.getElementById("btn-follow-ai").addEventListener("click", (ev) => {
    state.followAI = !state.followAI;
    ev.currentTarget.classList.toggle("active", state.followAI);
    if (state.followAI) pollLatestFile(true);
  });

  document.getElementById("btn-mode-code").addEventListener("click", () => setPovMode("code"));
  document.getElementById("btn-mode-diff").addEventListener("click", () => setPovMode("diff"));
  document.getElementById("btn-mode-git").addEventListener("click", () => setPovMode("git"));
  document.getElementById("btn-mode-stats").addEventListener("click", () => setPovMode("stats"));

  document.getElementById("btn-map-files").addEventListener("click", () => setMapMode("files"));
  document.getElementById("btn-map-arch").addEventListener("click", () => setMapMode("arch"));
  document.getElementById("btn-map-log").addEventListener("click", () => setMapMode("log"));

  // ── ROCK-SOLID DEBOUNCED TERMINAL FIT & RESPONSIVE LAYOUT CLAMPING ────
  let fitTimer = null;
  function scheduleTerminalFit(immediate = false) {
    clearTimeout(fitTimer);
    if (immediate) {
      primaryTerm.fit();
      if (state.splitMode) secondaryTerm.fit();
      return;
    }
    fitTimer = setTimeout(() => {
      primaryTerm.fit();
      if (state.splitMode) secondaryTerm.fit();
    }, 95);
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
  }

  // Observe real container dimension changes for both terminal hosts & graph wrap
  const ro = new ResizeObserver(() => {
    scheduleTerminalFit(false);
    drawCodeMap();
  });
  ro.observe(document.getElementById("slot-primary"));
  ro.observe(document.getElementById("slot-secondary"));
  ro.observe(document.getElementById("map-canvas-wrap"));

  // Splitters (cleanly clamped against remaining terminal space + debounced PTY resize)
  document.querySelectorAll(".splitter").forEach((sp) => {
    sp.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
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
        sp.classList.remove("dragging");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        scheduleTerminalFit(true);
        drawCodeMap();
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
    } else if (res.error) pathInput.style.borderColor = "var(--red)";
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
      if (!state.activeSessionId || !state.sessions.some((s) => s.id === state.activeSessionId)) {
        state.activeSessionId = state.sessions[0]?.id || null;
      }
      renderSessions();
    } catch (_) {}
  }

  window.addEventListener("resize", () => {
    clampPaneWidths();
    scheduleTerminalFit(false);
    drawCodeMap();
  });

  async function boot() {
    updateClock();
    setInterval(updateClock, 1000);
    await refreshSessions();
    syncTerminals();
    await Promise.all([refreshTelemetry(), refreshTree(), refreshGraph(), refreshTasks(), refreshLocalhost(), refreshEvents(), pollLatestFile(true)]);

    setInterval(refreshTelemetry, 2000);
    setInterval(refreshSessions, 2500);
    setInterval(pollLatestFile, 1800);
    setInterval(refreshLocalhost, 3000);
    setInterval(refreshEvents, 2500);
    setInterval(() => { refreshTree(); refreshGraph(); if (state.povMode === "git") refreshGitPanel(); }, 4500);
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
    if (ev.key === "Escape" && mapPaneEl.classList.contains("map-expanded")) toggleMapExpand(false);
  });

  // Font zoom A- / A+ (persisted in localStorage)
  let uiFontSize = Number(localStorage.getItem("mc_font_size") || 13);
  function applyFontSize(sz) {
    uiFontSize = Math.max(10, Math.min(18, sz));
    localStorage.setItem("mc_font_size", String(uiFontSize));
    primaryTerm.term.options.fontSize = uiFontSize;
    secondaryTerm.term.options.fontSize = uiFontSize;
    document.getElementById("pov-viewer").style.fontSize = `${Math.max(10, uiFontSize - 1.5)}px`;
    scheduleTerminalFit(true);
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
  applyFontSize(uiFontSize);

  boot();
})();
