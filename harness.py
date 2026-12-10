#!/usr/bin/env python3
"""Mission Control Meta-Harness Engine: state persistence, worktrees, structured bridges, and verify-retry loop."""

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple


DEFAULT_MACROS = [
    {"id": "review-diff", "label": "Review Diff", "prompt": "Review my current git diff and flag any bugs or edge cases."},
    {"id": "fix-tests", "label": "Fix Tests", "prompt": "Run the test suite and fix any failing tests."},
    {"id": "map-repo", "label": "Map Repo", "prompt": "Summarize this repository's architecture and key entrypoints."},
    {"id": "commit-msg", "label": "Commit Msg", "prompt": "Check git status and suggest a clean commit message."},
]

BUILTIN_AGENT_IDS = ("agy", "opencode", "shell")

AGENT_PRESETS = [
    {"id": "codex", "label": "Codex", "command": "codex", "color": "#4ade80", "hint": "OpenAI Codex CLI (npm i -g @openai/codex)"},
    {"id": "claude", "label": "Claude Code", "command": "claude", "color": "#f59e0b", "hint": "Anthropic Claude Code CLI (npm i -g @anthropic-ai/claude-code)"},
    {"id": "gemini", "label": "Gemini CLI", "command": "gemini", "color": "#56d4ff", "hint": "Google Gemini CLI (npm i -g @google/gemini-cli)"},
    {"id": "aider", "label": "Aider", "command": "aider", "color": "#f472b6", "hint": "Aider AI pair programmer (pipx install aider-chat)"},
    {"id": "qwen", "label": "Qwen Code", "command": "qwen", "color": "#a78bfa", "hint": "Qwen Code CLI (npm i -g @qwen-code/qwen-code)"},
]


def _run_cmd(cmd: List[str], cwd: Optional[str] = None, timeout: float = 10.0) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(
            cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=timeout,
        )
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return 1, "", str(e)


def _run_ok(cmd: List[str], cwd: Optional[str] = None, timeout: float = 5.0) -> str:
    rc, out, _ = _run_cmd(cmd, cwd=cwd, timeout=timeout)
    return out if rc == 0 else ""


def send_notification(title: str, body: str):
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", "-a", "Mission Control", "-u", "normal", title[:80], body[:200]],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


# ── PERSISTENT STATE & CUSTOM MACROS (~/.config/mission-control/state.json) ──
class StateStore:
    def __init__(self, path: Optional[Path] = None):
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else (Path.home() / ".config")
        self.path = path or (base / "mission-control" / "state.json")
        self.data = self._load()

    def _load(self) -> dict:
        default = {
            "sessions": [],
            "active_path": "",
            "notifications_enabled": True,
            "macros": list(DEFAULT_MACROS),
            "custom_agents": [],
            "ui_state": {},
        }
        if not self.path.is_file():
            return default
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8", errors="ignore"))
            if not isinstance(raw, dict):
                return default
            merged = dict(default)
            merged.update(raw)
            if not isinstance(merged.get("macros"), list) or not merged["macros"]:
                merged["macros"] = list(DEFAULT_MACROS)
            if not isinstance(merged.get("sessions"), list):
                merged["sessions"] = []
            if not isinstance(merged.get("custom_agents"), list):
                merged["custom_agents"] = []
            if not isinstance(merged.get("ui_state"), dict):
                merged["ui_state"] = {}
            return merged
        except Exception:
            return default

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def saved_sessions(self) -> List[str]:
        out = []
        for p in self.data.get("sessions", []):
            if isinstance(p, str) and os.path.isdir(p) and p not in out:
                out.append(p)
        return out

    def set_sessions(self, paths: List[str], active_path: Optional[str] = None):
        self.data["sessions"] = paths[:16]
        if active_path:
            self.data["active_path"] = active_path
        self.save()

    def get_macros(self) -> List[dict]:
        return list(self.data.get("macros", DEFAULT_MACROS))

    def add_macro(self, label: str, prompt: str) -> dict:
        clean_lbl = label.strip()[:36]
        clean_prompt = prompt.strip()
        if not clean_lbl or not clean_prompt:
            raise ValueError("Macro label and prompt are required")
        mid = re.sub(r"[^a-z0-9]+", "-", clean_lbl.lower()).strip("-") or f"macro-{int(time.time())}"
        macros = self.get_macros()
        existing = {m.get("id") for m in macros}
        if mid in existing:
            mid = f"{mid}-{int(time.time()) % 1000}"
        rec = {"id": mid, "label": clean_lbl, "prompt": clean_prompt}
        macros.append(rec)
        self.data["macros"] = macros
        self.save()
        return rec

    def delete_macro(self, macro_id: str) -> bool:
        macros = self.get_macros()
        nxt = [m for m in macros if m.get("id") != macro_id]
        if len(nxt) == len(macros):
            return False
        self.data["macros"] = nxt if nxt else list(DEFAULT_MACROS)
        self.save()
        return True

    def get_agents(self) -> List[dict]:
        out: List[dict] = []
        seen = set(BUILTIN_AGENT_IDS)
        for item in self.data.get("custom_agents", []):
            if not isinstance(item, dict):
                continue
            aid = str(item.get("id") or "").strip().lower()
            cmd = str(item.get("command") or "").strip()
            lbl = str(item.get("label") or aid).strip()[:28]
            col = str(item.get("color") or "#4ade80").strip()
            if not aid or not cmd or aid in seen or not re.match(r"^[a-z0-9][a-z0-9_-]{0,23}$", aid):
                continue
            seen.add(aid)
            out.append({"id": aid, "label": lbl or aid, "command": cmd, "color": col})
        return out

    def add_agent(self, label: str, command: str, agent_id: Optional[str] = None, color: Optional[str] = None) -> dict:
        clean_lbl = str(label or "").strip()[:28]
        clean_cmd = str(command or "").strip()[:180]
        if not clean_lbl or not clean_cmd:
            raise ValueError("Agent label and command are required")
        if "\n" in clean_cmd or "\r" in clean_cmd:
            raise ValueError("Agent command must be a single line")
        raw_id = str(agent_id or clean_lbl).strip().lower()
        aid = re.sub(r"[^a-z0-9_-]+", "-", raw_id).strip("-_")[:24]
        if not aid or not aid[0].isalnum():
            aid = f"agent-{int(time.time()) % 10000}"
        if aid in BUILTIN_AGENT_IDS:
            raise ValueError(f"'{aid}' is a built-in agent")
        agents = self.get_agents()
        existing = {a["id"] for a in agents}
        if aid in existing:
            raise ValueError(f"Agent '{aid}' already exists")
        if len(agents) >= 8:
            raise ValueError("Maximum 8 custom agents supported")
        clean_col = str(color or "#4ade80").strip()
        if not re.match(r"^#[0-9a-fA-F]{3,8}$", clean_col):
            clean_col = "#4ade80"
        rec = {"id": aid, "label": clean_lbl, "command": clean_cmd, "color": clean_col}
        agents.append(rec)
        self.data["custom_agents"] = agents
        self.save()
        return rec

    def delete_agent(self, agent_id: str) -> bool:
        aid = str(agent_id or "").strip().lower()
        if aid in BUILTIN_AGENT_IDS:
            return False
        agents = self.get_agents()
        nxt = [a for a in agents if a["id"] != aid]
        if len(nxt) == len(agents):
            return False
        self.data["custom_agents"] = nxt
        self.save()
        return True

    def notifications_enabled(self) -> bool:
        return bool(self.data.get("notifications_enabled", True))

    def set_notifications_enabled(self, enabled: bool):
        self.data["notifications_enabled"] = bool(enabled)
        self.save()

    def get_ui_state(self) -> dict:
        ui = self.data.get("ui_state")
        return dict(ui) if isinstance(ui, dict) else {}

    def update_ui_state(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            return self.get_ui_state()
        ui = self.get_ui_state()
        for k, v in patch.items():
            if k == "workspaces" and isinstance(v, dict):
                ws_map = dict(ui.get("workspaces") or {}) if isinstance(ui.get("workspaces"), dict) else {}
                for wk, wv in v.items():
                    if isinstance(wv, dict):
                        cur = dict(ws_map.get(wk) or {}) if isinstance(ws_map.get(wk), dict) else {}
                        cur.update(wv)
                        ws_map[wk] = cur
                # Cap stored workspace entries cleanly
                if len(ws_map) > 24:
                    for old_k in list(ws_map.keys())[:-24]:
                        ws_map.pop(old_k, None)
                ui["workspaces"] = ws_map
            else:
                ui[k] = v
        if isinstance(ui.get("active_path"), str) and ui["active_path"]:
            self.data["active_path"] = ui["active_path"]
        self.data["ui_state"] = ui
        self.save()
        return ui


# ── GIT WORKTREE ISOLATION MANAGER ───────────────────────────────────────────
class WorktreeManager:
    """Create, track, diff, merge, and remove isolated git worktrees per agent."""

    def __init__(self, repo_path: str):
        self.repo_path = os.path.abspath(repo_path)
        self.wt_root = Path(self.repo_path) / ".mc-worktrees"

    def is_git(self) -> bool:
        return _run_ok(["git", "rev-parse", "--is-inside-work-tree"], cwd=self.repo_path).strip() == "true"

    def _ensure_git_exclude(self):
        git_dir = _run_ok(["git", "rev-parse", "--git-common-dir"], cwd=self.repo_path).strip()
        if not git_dir:
            return
        excl = Path(git_dir if os.path.isabs(git_dir) else os.path.join(self.repo_path, git_dir)) / "info" / "exclude"
        try:
            excl.parent.mkdir(parents=True, exist_ok=True)
            cur = excl.read_text(encoding="utf-8", errors="ignore") if excl.is_file() else ""
            if ".mc-worktrees/" not in cur:
                with excl.open("a", encoding="utf-8") as f:
                    if cur and not cur.endswith("\n"):
                        f.write("\n")
                    f.write(".mc-worktrees/\n")
        except OSError:
            pass

    def list_worktrees(self, agent_cwds: Optional[Dict[str, str]] = None) -> List[dict]:
        if not self.is_git():
            return []
        raw = _run_ok(["git", "worktree", "list", "--porcelain"], cwd=self.repo_path)
        entries: List[dict] = []
        cur: dict = {}
        for line in raw.splitlines() + [""]:
            if not line.strip():
                if cur.get("path"):
                    entries.append(cur)
                cur = {}
                continue
            if line.startswith("worktree "):
                cur["path"] = os.path.abspath(line[9:].strip())
            elif line.startswith("HEAD "):
                cur["head"] = line[5:].strip()[:8]
            elif line.startswith("branch "):
                cur["branch"] = line[7:].strip().replace("refs/heads/", "")
            elif line.strip() == "detached":
                cur["branch"] = "detached"

        agent_cwds = agent_cwds or {}
        out: List[dict] = []
        for ent in entries:
            p = ent["path"]
            is_main = os.path.abspath(p) == self.repo_path
            is_mc = p.startswith(str(self.wt_root) + os.sep)
            bound_agents = [ag for ag, c in agent_cwds.items() if os.path.abspath(c) == p]
            changed = 0
            ins = dels = 0
            if os.path.isdir(p):
                porc = _run_ok(["git", "status", "--porcelain=v1"], cwd=p)
                changed = sum(1 for l in porc.splitlines() if l.strip())
                stat = _run_ok(["git", "diff", "--shortstat"], cwd=p)
                m_ins = re.search(r"(\d+) insertion", stat)
                m_del = re.search(r"(\d+) deletion", stat)
                ins = int(m_ins.group(1)) if m_ins else 0
                dels = int(m_del.group(1)) if m_del else 0
            out.append({
                "path": p,
                "name": os.path.basename(p),
                "branch": ent.get("branch", "detached"),
                "head": ent.get("head", ""),
                "is_main": is_main,
                "is_mc": is_mc,
                "bound_agents": bound_agents,
                "changed": changed,
                "ins": ins,
                "dels": dels,
            })
        return out

    def create(self, agent: str, task_slug: str = "", base_ref: str = "HEAD") -> dict:
        if not self.is_git():
            raise ValueError("Workspace is not a Git repository")
        self._ensure_git_exclude()
        self.wt_root.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", task_slug.strip()).strip("-").lower()[:28]
        if not slug:
            slug = time.strftime("%H%M%S")
        branch = f"mc/{agent}-{slug}"
        wt_path = self.wt_root / f"{agent}-{slug}"
        if wt_path.exists():
            branch = f"mc/{agent}-{slug}-{int(time.time()) % 1000}"
            wt_path = self.wt_root / f"{agent}-{slug}-{int(time.time()) % 1000}"

        rc, out, err = _run_cmd(
            ["git", "worktree", "add", "-b", branch, str(wt_path), base_ref],
            cwd=self.repo_path, timeout=15.0,
        )
        if rc != 0:
            raise ValueError((err or out).strip() or "git worktree add failed")
        return {"path": str(wt_path), "branch": branch, "agent": agent}

    def merge(self, branch: str) -> str:
        if not self.is_git():
            raise ValueError("Not a git repository")
        if not branch or branch in ("main", "master", "detached"):
            raise ValueError("Cannot merge main/detached branch")
        rc, out, err = _run_cmd(["git", "merge", "--no-ff", branch, "-m", f"Merge worktree {branch}"], cwd=self.repo_path, timeout=15.0)
        if rc != 0:
            raise ValueError((err or out).strip() or "Merge failed (resolve conflicts in terminal)")
        return (out or "Merged cleanly").strip()

    def remove(self, wt_path: str, delete_branch: bool = True) -> str:
        abs_wt = os.path.abspath(wt_path)
        if abs_wt == self.repo_path:
            raise ValueError("Cannot remove the main workspace worktree")
        if not abs_wt.startswith(str(self.wt_root) + os.sep):
            raise ValueError("Refusing to remove worktree outside .mc-worktrees/")
        branch = _run_ok(["git", "branch", "--show-current"], cwd=abs_wt).strip() if os.path.isdir(abs_wt) else ""
        rc, out, err = _run_cmd(["git", "worktree", "remove", "--force", abs_wt], cwd=self.repo_path, timeout=10.0)
        if rc != 0:
            raise ValueError((err or out).strip() or "git worktree remove failed")
        if delete_branch and branch and branch.startswith("mc/"):
            _run_cmd(["git", "branch", "-D", branch], cwd=self.repo_path, timeout=5.0)
        return branch or os.path.basename(abs_wt)


# ── STRUCTURED HARNESS API BRIDGE (AGY ConversationService + OpenCode HTTP) ──
class StructuredBridge:
    """Detects and calls structured Antigravity & OpenCode local APIs when available."""

    def _agy_credentials(self) -> Tuple[str, str]:
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        if addr and csrf:
            return addr, csrf
        # Probe ~/.gemini/antigravity-cli/daemon/ for active daemon metadata JSON if present
        daemon_dir = Path.home() / ".gemini" / "antigravity-cli" / "daemon"
        if daemon_dir.is_dir():
            for jf in sorted(daemon_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    d = json.loads(jf.read_text(encoding="utf-8", errors="ignore"))
                    a = str(d.get("address") or d.get("ls_address") or "")
                    c = str(d.get("csrf_token") or d.get("csrfToken") or "")
                    if not a and d.get("port"):
                        a = f"127.0.0.1:{d['port']}"
                    if a and c:
                        return a, c
                except Exception:
                    continue
        return "", ""

    def _agy_rpc(self, method: str, payload: dict, timeout: float = 3.0) -> Tuple[bool, dict]:
        addr, csrf = self._agy_credentials()
        if not addr or not csrf:
            return False, {"error": "ANTIGRAVITY_LS_ADDRESS / CSRF token not detected"}
        url = f"http://{addr}/product.v1.ConversationService/{method}"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return True, json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
        except Exception as e:
            return False, {"error": str(e)}

    def _opencode_url(self) -> str:
        env_url = os.environ.get("OPENCODE_SERVER_URL", "").strip().rstrip("/")
        if env_url:
            return env_url
        # Probe default OpenCode serve port (4096)
        for port in (4096,):
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}/session", method="GET")
                with urllib.request.urlopen(req, timeout=0.35) as resp:
                    if resp.status == 200:
                        return f"http://127.0.0.1:{port}"
            except Exception:
                pass
        return ""

    def status(self) -> dict:
        agy_addr, agy_csrf = self._agy_credentials()
        agy_ok = False
        agy_convs = 0
        if agy_addr and agy_csrf:
            ok, data = self._agy_rpc("ListConversations", {"pageSize": 5}, timeout=1.0)
            if ok:
                agy_ok = True
                agy_convs = len(data.get("conversations") or [])

        oc_url = self._opencode_url()
        oc_ok = bool(oc_url)
        return {
            "agy": {
                "connected": agy_ok,
                "mode": "ConversationService API" if agy_ok else "PTY Interactive",
                "address": agy_addr if agy_ok else "",
                "conversations": agy_convs,
            },
            "opencode": {
                "connected": oc_ok,
                "mode": f"HTTP API ({oc_url})" if oc_ok else "PTY Interactive",
                "url": oc_url,
            },
        }

    def dispatch_agy_conversation(self, prompt: str, title: str = "", model: str = "") -> Tuple[bool, dict]:
        payload: dict = {"prompt": [{"text": prompt}]}
        if title:
            payload["title"] = title[:80]
        if model:
            payload["model"] = model
        proj_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        if proj_id:
            payload["projectId"] = proj_id
        return self._agy_rpc("CreateConversation", payload, timeout=5.0)

    def dispatch_opencode_http(self, prompt: str) -> Tuple[bool, dict]:
        base = self._opencode_url()
        if not base:
            return False, {"error": "No OpenCode HTTP server detected"}
        try:
            # Create a session then send prompt
            req_s = urllib.request.Request(
                f"{base}/session", data=b"{}", method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_s, timeout=3.0) as resp:
                sess = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            sid = sess.get("id")
            if not sid:
                return False, {"error": "OpenCode did not return session id"}
            req_m = urllib.request.Request(
                f"{base}/session/{sid}/prompt_async",
                data=json.dumps({"parts": [{"type": "text", "text": prompt}]}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req_m, timeout=3.0) as resp:
                return True, {"session_id": sid, "status": resp.status}
        except Exception as e:
            return False, {"error": str(e)}


# ── AUTOMATED VERIFY-AND-RETRY LOOP WITH TOKEN BUDGET GUARD ──────────────────
class VerifyRetryLoop:
    """Runs verify command, feeds structured failures to agent, repeats until green or budget cap."""

    def __init__(
        self,
        get_cwd: Callable[[str], str],
        send_prompt: Callable[[str, str], asyncio.Future],
        get_agent_status: Callable[[str], str],
        get_active_tokens: Callable[[], int],
        on_event: Callable[[str, str], None],
        on_notify: Callable[[str, str], None],
        recall_memory=None,
    ):
        self._get_cwd = get_cwd
        self._send_prompt = send_prompt
        self._get_agent_status = get_agent_status
        self._get_active_tokens = get_active_tokens
        self._on_event = on_event
        self._on_notify = on_notify
        self._recall_memory = recall_memory
        self._task: Optional[asyncio.Task] = None
        self.state = "idle"  # idle | running | passed | failed | budget_stopped | stopped
        self.agent = "agy"
        self.command = ""
        self.attempt = 0
        self.max_retries = 3
        self.token_budget = 0
        self.tokens_start = 0
        self.tokens_used = 0
        self.last_rc: Optional[int] = None
        self.last_output = ""
        self.started_at = 0.0
        self.updated_at = 0.0
        self.phase = "Ready"
        self.history: List[dict] = []

    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def to_dict(self) -> dict:
        return {
            "state": self.state,
            "running": self.is_running(),
            "agent": self.agent,
            "command": self.command,
            "attempt": self.attempt,
            "max_retries": self.max_retries,
            "token_budget": self.token_budget,
            "tokens_used": self.tokens_used,
            "last_rc": self.last_rc,
            "last_output": self.last_output[-2400:],
            "phase": self.phase,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "history": self.history[-8:],
        }

    def start(self, loop: asyncio.AbstractEventLoop, agent: str, command: str, max_retries: int = 3, token_budget: int = 0):
        self.stop()
        if not command.strip():
            raise ValueError("Verify command is required")
        self.agent = agent if agent in ("agy", "opencode") else "agy"
        self.command = command.strip()
        self.max_retries = max(1, min(int(max_retries), 10))
        self.token_budget = max(0, int(token_budget))
        self.attempt = 0
        self.tokens_start = self._get_active_tokens()
        self.tokens_used = 0
        self.last_rc = None
        self.last_output = ""
        self.history = []
        self.state = "running"
        self.phase = "Starting verification…"
        self.started_at = time.time()
        self.updated_at = self.started_at
        self._task = loop.create_task(self._run())
        self._on_event("harness", f"Verify loop started ({self.agent}): {self.command}")

    def stop(self):
        if self._task and not self._task.done():
            self._task.cancel()
            self.state = "stopped"
            self.phase = "Stopped by user"
            self.updated_at = time.time()
            self._on_event("harness", "Verify loop stopped")
        self._task = None

    async def _exec_verify(self, cwd: str) -> Tuple[int, str]:
        proc = await asyncio.create_subprocess_shell(
            self.command,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=120.0)
            out = stdout.decode("utf-8", errors="replace") if stdout else ""
            return int(proc.returncode or 0), out
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return 124, "[Mission Control] Verify command timed out after 120s"

    async def _wait_for_agent_settle(self, timeout_s: float = 180.0):
        # Give agent a moment to start streaming, then wait until idle for 5s
        t0 = time.time()
        saw_working = False
        idle_since = 0.0
        await asyncio.sleep(2.5)
        while time.time() - t0 < timeout_s:
            cur_tok = max(0, self._get_active_tokens() - self.tokens_start)
            self.tokens_used = cur_tok
            if self.token_budget > 0 and cur_tok >= self.token_budget:
                return "budget"
            st = self._get_agent_status(self.agent)
            if st == "working":
                saw_working = True
                idle_since = 0.0
            elif st == "exited":
                return "exited"
            else:
                if idle_since == 0.0:
                    idle_since = time.time()
                # If agent started working and went idle for 6s, or stayed idle 18s without output
                need = 6.0 if saw_working else 18.0
                if time.time() - idle_since >= need:
                    return "settled"
            await asyncio.sleep(1.5)
        return "timeout"

    async def _run(self):
        try:
            for att in range(1, self.max_retries + 1):
                self.attempt = att
                self.phase = f"Attempt {att}/{self.max_retries}: running `{self.command}`"
                self.updated_at = time.time()
                cwd = self._get_cwd(self.agent)
                rc, out = await self._exec_verify(cwd)
                self.last_rc = rc
                self.last_output = out
                self.tokens_used = max(0, self._get_active_tokens() - self.tokens_start)
                self.history.append({
                    "attempt": att,
                    "rc": rc,
                    "ts": time.strftime("%H:%M:%S"),
                    "summary": (out.strip().splitlines()[-1] if out.strip() else f"exit {rc}")[:90],
                })

                if rc == 0:
                    self.state = "passed"
                    self.phase = f"GREEN on attempt {att}/{self.max_retries}"
                    self.updated_at = time.time()
                    self._on_event("harness", f"Verify loop PASSED on attempt {att} ({self.command})")
                    self._on_notify("Mission Control — Verify PASSED", f"{self.command} passed on attempt {att}")
                    return

                if self.token_budget > 0 and self.tokens_used >= self.token_budget:
                    self.state = "budget_stopped"
                    self.phase = f"Stopped: token budget ({self.tokens_used:,} >= {self.token_budget:,})"
                    self.updated_at = time.time()
                    self._on_event("harness", self.phase)
                    self._on_notify("Mission Control — Budget Cap Hit", self.phase)
                    return

                if att >= self.max_retries:
                    break

                # Feed compact failure tail (+ Persyst recalled rules/decisions if available)
                tail = "\n".join(out.strip().splitlines()[-25:])[:1400]
                mem_block = ""
                if self._recall_memory:
                    try:
                        mem_txt = await asyncio.wait_for(
                            self._recall_memory(f"{self.command} {tail[:240]}"),
                            timeout=3.0,
                        )
                        if mem_txt:
                            mem_block = f"\n\n[Persyst Project Memory]\n{mem_txt[:900]}"
                    except Exception:
                        pass
                fix_prompt = (
                    f"[Mission Control Verify Loop — Attempt {att}/{self.max_retries}] "
                    f"Command `{self.command}` failed (exit {rc}). "
                    f"Fix the root cause concisely. Failure output:\n{tail}{mem_block}"
                )
                self.phase = f"Attempt {att} failed (rc {rc}) — dispatched fix to {self.agent.upper()}, waiting…"
                self.updated_at = time.time()
                self._on_event("harness", f"Attempt {att} failed (rc {rc}) → sent failure to {self.agent.upper()}")
                await self._send_prompt(self.agent, fix_prompt)

                reason = await self._wait_for_agent_settle()
                if reason == "budget":
                    self.state = "budget_stopped"
                    self.phase = f"Stopped mid-turn: token budget exceeded ({self.tokens_used:,})"
                    self.updated_at = time.time()
                    self._on_event("harness", self.phase)
                    self._on_notify("Mission Control — Budget Cap Hit", self.phase)
                    return

            self.state = "failed"
            self.phase = f"Failed after {self.max_retries} attempts (last rc {self.last_rc})"
            self.updated_at = time.time()
            self._on_event("harness", self.phase)
            self._on_notify("Mission Control — Verify FAILED", f"{self.command} still failing after {self.max_retries} attempts")
        except asyncio.CancelledError:
            self.state = "stopped"
            self.phase = "Stopped"
            self.updated_at = time.time()
            raise
        except Exception as e:
            self.state = "failed"
            self.phase = f"Error: {e}"
            self.updated_at = time.time()
