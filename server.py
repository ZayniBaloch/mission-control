#!/usr/bin/env python3
"""Mission Control v2 — hyper-nerdy async backend for GTK4/WebKitGTK cockpit."""

import asyncio
import fcntl
import json
import os
import pty
import re
import signal
import struct
import subprocess
import termios
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from aiohttp import WSMsgType, web

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"

IGNORE_DIRS = {
    ".git", "node_modules", ".next", "dist", "build", "target",
    ".venv", "venv", "__pycache__", ".cache", ".wrangler", ".pytest_cache",
    "coverage", ".turbo", ".parcel-cache", ".mypy_cache",
}

DEV_PROCS = (
    "node", "next", "vite", "bun", "deno", "python", "uvicorn", "gunicorn",
    "flask", "ruby", "rails", "go", "cargo", "java", "php", "nginx", "caddy",
    "mongod", "postgres", "redis", "docker-proxy", "hugo", "astro",
)

EXT_LANG = {
    ".js": ("JavaScript", "#e0af68"), ".mjs": ("JavaScript", "#e0af68"), ".cjs": ("JavaScript", "#e0af68"),
    ".ts": ("TypeScript", "#56d4ff"), ".tsx": ("TSX", "#56d4ff"), ".jsx": ("JSX", "#f59e0b"),
    ".py": ("Python", "#7aa2f7"), ".rs": ("Rust", "#ff9e64"), ".go": ("Go", "#56d4ff"),
    ".html": ("HTML", "#f7768e"), ".css": ("CSS", "#bb9af7"), ".scss": ("SCSS", "#bb9af7"),
    ".json": ("JSON", "#9ece6a"), ".md": ("Markdown", "#73daca"), ".mdc": ("Markdown", "#73daca"),
    ".sql": ("SQL", "#2ac3de"), ".sh": ("Shell", "#9ece6a"), ".zsh": ("Shell", "#9ece6a"),
    ".yml": ("YAML", "#bb9af7"), ".yaml": ("YAML", "#bb9af7"), ".toml": ("TOML", "#ff9e64"),
    ".tex": ("LaTeX", "#c0caf5"), ".c": ("C", "#7aa2f7"), ".cpp": ("C++", "#7aa2f7"),
}

SELF_PORT = 0


def run_cmd(cmd: List[str], cwd: Optional[str] = None, timeout: float = 3.0) -> Tuple[int, str, str]:
    try:
        r = subprocess.run(
            cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=timeout,
        )
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return 1, "", str(e)


def run_ok(cmd: List[str], cwd: Optional[str] = None, timeout: float = 2.5) -> str:
    rc, out, _ = run_cmd(cmd, cwd=cwd, timeout=timeout)
    return out if rc == 0 else ""


# ── LIVE LINUX SYSTEM TELEMETRY (pure /proc & /sys, <2ms) ────────────────────
class SystemTelemetry:
    def __init__(self):
        self._prev_cpu = None
        self._prev_net = None
        self._prev_net_t = 0.0
        self.cpu_history: List[float] = []

    def _read_cpu_pct(self) -> Tuple[float, List[float]]:
        try:
            lines = open("/proc/stat").read().splitlines()
        except OSError:
            return 0.0, []
        parsed = {}
        for l in lines:
            if not l.startswith("cpu"):
                break
            parts = l.split()
            vals = [int(x) for x in parts[1:9]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            parsed[parts[0]] = (idle, total)

        if self._prev_cpu is None:
            self._prev_cpu = parsed
            return 0.0, [0.0] * (len(parsed) - 1)

        def pct(k):
            if k not in self._prev_cpu:
                return 0.0
            i0, t0 = self._prev_cpu[k]
            i1, t1 = parsed[k]
            dt = max(1, t1 - t0)
            di = max(0, i1 - i0)
            return round(100.0 * (1.0 - di / dt), 1)

        total_pct = pct("cpu")
        cores = [pct(k) for k in sorted(parsed.keys()) if k != "cpu"]
        self._prev_cpu = parsed
        return total_pct, cores

    def _read_mem(self) -> dict:
        info = {}
        try:
            for l in open("/proc/meminfo"):
                parts = l.split()
                if len(parts) >= 2:
                    info[parts[0].rstrip(":")] = int(parts[1])
        except OSError:
            pass
        mt = info.get("MemTotal", 1)
        ma = info.get("MemAvailable", 0)
        st = info.get("SwapTotal", 0)
        sf = info.get("SwapFree", 0)
        used = max(0, mt - ma)
        sused = max(0, st - sf)
        return {
            "used_gb": round(used / 1048576.0, 2),
            "total_gb": round(mt / 1048576.0, 2),
            "pct": round(100.0 * used / max(1, mt), 1),
            "swap_used_gb": round(sused / 1048576.0, 2),
            "swap_total_gb": round(st / 1048576.0, 2),
            "swap_pct": round(100.0 * sused / max(1, st), 1) if st else 0.0,
        }

    def _read_temp(self) -> Optional[float]:
        # Prefer x86_pkg_temp or coretemp
        best = None
        try:
            for tz in Path("/sys/class/thermal").glob("thermal_zone*"):
                tname = (tz / "type").read_text().strip().lower()
                tval = int((tz / "temp").read_text().strip()) / 1000.0
                if "pkg" in tname or "x86" in tname or "cpu" in tname:
                    return round(tval, 1)
                if best is None and 10 < tval < 115:
                    best = round(tval, 1)
        except Exception:
            pass
        return best

    def _read_battery(self) -> Optional[dict]:
        try:
            for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
                cap = int((bat / "capacity").read_text().strip())
                status = (bat / "status").read_text().strip()
                watts = None
                pnow = bat / "power_now"
                if pnow.exists():
                    watts = round(int(pnow.read_text().strip()) / 1_000_000.0, 1)
                else:
                    cnow = bat / "current_now"
                    vnow = bat / "voltage_now"
                    if cnow.exists() and vnow.exists():
                        watts = round((int(cnow.read_text().strip()) * int(vnow.read_text().strip())) / 1e12, 1)
                return {"pct": cap, "status": status, "watts": watts}
        except Exception:
            pass
        return None

    def _read_net(self) -> Tuple[float, float]:
        now = time.time()
        rx = tx = 0
        try:
            for l in open("/proc/net/dev").read().splitlines()[2:]:
                if ":" not in l:
                    continue
                iface, rest = l.split(":", 1)
                iface = iface.strip()
                if iface == "lo":
                    continue
                vals = rest.split()
                rx += int(vals[0])
                tx += int(vals[8])
        except OSError:
            return 0.0, 0.0

        if self._prev_net is None:
            self._prev_net = (rx, tx)
            self._prev_net_t = now
            return 0.0, 0.0

        dt = max(0.2, now - self._prev_net_t)
        rx_s = max(0.0, (rx - self._prev_net[0]) / dt)
        tx_s = max(0.0, (tx - self._prev_net[1]) / dt)
        self._prev_net = (rx, tx)
        self._prev_net_t = now
        return rx_s, tx_s

    def snapshot(self) -> dict:
        cpu, cores = self._read_cpu_pct()
        self.cpu_history.append(cpu)
        if len(self.cpu_history) > 28:
            self.cpu_history = self.cpu_history[-28:]
        try:
            l1, l5, l15 = os.getloadavg()
            load = f"{l1:.2f} {l5:.2f}"
        except OSError:
            load = "0.00 0.00"
        rx_s, tx_s = self._read_net()
        return {
            "cpu": cpu,
            "cores": cores,
            "cpu_history": self.cpu_history,
            "mem": self._read_mem(),
            "temp": self._read_temp(),
            "battery": self._read_battery(),
            "net_rx": round(rx_s, 1),
            "net_tx": round(tx_s, 1),
            "load": load,
        }


# ── PTY MANAGER ──────────────────────────────────────────────────────────────
class PtyProcess:
    def __init__(self, agent: str, cwd: str, on_event=None):
        self.agent = agent
        self.cwd = cwd
        self.on_event = on_event
        self.master_fd: Optional[int] = None
        self.pid: Optional[int] = None
        self.clients: Set[web.WebSocketResponse] = set()
        self.buffer = bytearray()
        self.max_buffer = 96_000
        self.last_output = 0.0
        self.started = False
        self.exited = False
        self.exit_code: Optional[int] = None
        self.cols = 100
        self.rows = 30
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._was_working = False

    def status(self) -> str:
        if not self.started:
            return "stopped"
        if self.exited:
            return "exited"
        if time.time() - self.last_output < 3.5:
            return "working"
        return "idle"

    def _build_command(self) -> List[str]:
        if self.agent == "agy":
            return ["zsh", "-ic", "clear; agy; exec zsh"]
        if self.agent == "opencode":
            return ["zsh", "-ic", "clear; opencode; exec zsh"]
        return ["zsh", "-i"]

    def start(self, loop: asyncio.AbstractEventLoop):
        if self.started and not self.exited:
            return
        self.close()
        self._loop = loop
        master_fd, slave_fd = pty.openpty()
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.rows, self.cols, 0, 0))

        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["MC_QUIET"] = "1"
        env["TERM_PROGRAM"] = "mission-control"
        local_bin = str(Path.home() / ".local" / "bin")
        if local_bin not in env.get("PATH", ""):
            env["PATH"] = f"{local_bin}:{env.get('PATH', '')}"

        proc = subprocess.Popen(
            self._build_command(),
            cwd=self.cwd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave_fd)

        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        self.master_fd = master_fd
        self.pid = proc.pid
        self.started = True
        self.exited = False
        self.exit_code = None
        self.last_output = time.time()
        self.buffer.clear()
        loop.add_reader(master_fd, self._on_readable)
        if self.on_event:
            self.on_event("agent", f"{self.agent.upper()} session started (pid {self.pid})")

    def _on_readable(self):
        if self.master_fd is None:
            return
        try:
            data = os.read(self.master_fd, 16384)
        except BlockingIOError:
            return
        except OSError:
            data = b""

        if not data:
            self._handle_exit()
            return

        now = time.time()
        if not self._was_working and now - self.last_output > 6.0 and self.on_event:
            self.on_event("agent", f"{self.agent.upper()} streaming output")
        self._was_working = True
        self.last_output = now
        self.buffer.extend(data)
        if len(self.buffer) > self.max_buffer:
            del self.buffer[: len(self.buffer) - self.max_buffer]

        text = data.decode("utf-8", errors="replace")
        for ws in list(self.clients):
            if not ws.closed:
                asyncio.ensure_future(self._send_safe(ws, text))

    async def _send_safe(self, ws: web.WebSocketResponse, text: str):
        try:
            await ws.send_str(text)
        except Exception:
            self.clients.discard(ws)

    def _handle_exit(self):
        if self.master_fd is not None and self._loop is not None:
            try:
                self._loop.remove_reader(self.master_fd)
            except Exception:
                pass
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        if self.pid is not None:
            try:
                _, st = os.waitpid(self.pid, os.WNOHANG)
                if os.WIFEXITED(st):
                    self.exit_code = os.WEXITSTATUS(st)
            except ChildProcessError:
                pass
        self.exited = True
        if self.on_event:
            self.on_event("agent", f"{self.agent.upper()} exited (code {self.exit_code})")
        msg = "\r\n\x1b[38;2;224;175;104m[Session exited — click Restart to relaunch]\x1b[0m\r\n"
        for ws in list(self.clients):
            if not ws.closed:
                asyncio.ensure_future(self._send_safe(ws, msg))

    def write(self, data: bytes):
        if self.master_fd is not None and not self.exited:
            try:
                os.write(self.master_fd, data)
            except OSError:
                pass

    def resize(self, cols: int, rows: int):
        cols = max(20, min(cols, 400))
        rows = max(5, min(rows, 150))
        self.cols = cols
        self.rows = rows
        if self.master_fd is not None and not self.exited:
            try:
                fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                if self.pid is not None:
                    try:
                        os.killpg(os.getpgid(self.pid), signal.SIGWINCH)
                    except OSError:
                        pass
            except OSError:
                pass

    def close(self):
        if self.master_fd is not None and self._loop is not None:
            try:
                self._loop.remove_reader(self.master_fd)
            except Exception:
                pass
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        if self.pid is not None:
            try:
                os.killpg(os.getpgid(self.pid), signal.SIGTERM)
            except Exception:
                try:
                    os.kill(self.pid, signal.SIGTERM)
                except Exception:
                    pass
            try:
                os.waitpid(self.pid, os.WNOHANG)
            except Exception:
                pass
            self.pid = None
        self.exited = True


# ── PROJECT SESSION ──────────────────────────────────────────────────────────
class ProjectSession:
    def __init__(self, path: str):
        self.id = uuid.uuid4().hex[:8]
        self.path = os.path.abspath(os.path.expanduser(path))
        self.name = os.path.basename(self.path) or "root"
        self.created_at = time.time()
        self.events: List[dict] = []
        self._last_mtimes: Dict[str, float] = {}
        self.log_event("sys", f"Opened workspace {self.name}")
        self.ptys: Dict[str, PtyProcess] = {
            "agy": PtyProcess("agy", self.path, on_event=self.log_event),
            "opencode": PtyProcess("opencode", self.path, on_event=self.log_event),
            "shell": PtyProcess("shell", self.path, on_event=self.log_event),
        }

    def log_event(self, kind: str, msg: str, path: Optional[str] = None):
        self.events.insert(0, {
            "ts": time.strftime("%H:%M:%S"),
            "epoch": time.time(),
            "kind": kind,
            "msg": msg,
            "path": path,
        })
        if len(self.events) > 80:
            self.events = self.events[:80]

    def git_summary(self) -> dict:
        in_git = run_ok(["git", "rev-parse", "--is-inside-work-tree"], cwd=self.path).strip() == "true"
        if not in_git:
            return {"in_git": False, "branch": "", "changed": 0, "ins": 0, "dels": 0, "statuses": {}, "staged": [], "unstaged": []}
        branch = run_ok(["git", "branch", "--show-current"], cwd=self.path).strip() or "detached"
        porcelain = run_ok(["git", "status", "--porcelain=v1", "-uall"], cwd=self.path)
        statuses: Dict[str, str] = {}
        staged = []
        unstaged = []
        for line in porcelain.splitlines():
            if len(line) < 4:
                continue
            x, y = line[0], line[1]
            rel = line[3:].strip().strip('"')
            if " -> " in rel:
                rel = rel.split(" -> ")[-1]
            code = (x + y).strip() or "M"
            statuses[rel] = code
            if x not in (" ", "?"):
                staged.append({"path": rel, "code": x})
            if y != " " or x == "?":
                unstaged.append({"path": rel, "code": "?" if x == "?" else y})

            # Detect live file modification changes for timeline
            full = os.path.join(self.path, rel)
            if os.path.isfile(full):
                try:
                    mt = os.path.getmtime(full)
                    prev = self._last_mtimes.get(rel)
                    if prev is not None and mt > prev + 0.2:
                        self.log_event("file", f"{'NEW' if code == '??' else 'MOD'} {rel}", path=rel)
                    self._last_mtimes[rel] = mt
                except OSError:
                    pass

        stat = run_ok(["git", "diff", "--shortstat"], cwd=self.path).strip()
        ins = int(m.group(1)) if (m := re.search(r"(\d+) insertion", stat)) else 0
        dels = int(m.group(1)) if (m := re.search(r"(\d+) deletion", stat)) else 0
        return {
            "in_git": True,
            "branch": branch,
            "changed": len(statuses),
            "ins": ins,
            "dels": dels,
            "statuses": statuses,
            "staged": staged,
            "unstaged": unstaged,
        }

    def detect_tasks(self) -> List[dict]:
        tasks = []
        pkg = Path(self.path) / "package.json"
        if pkg.is_file():
            try:
                data = json.loads(pkg.read_text(errors="ignore"))
                scripts = data.get("scripts", {})
                prio = ("dev", "start", "test", "build", "lint", "typecheck", "format")
                ordered = [k for k in prio if k in scripts] + [k for k in scripts if k not in prio]
                for k in ordered[:8]:
                    tasks.append({"label": f"npm run {k}", "short": k, "cmd": f"npm run {k}", "kind": "npm"})
            except Exception:
                pass
        mk = Path(self.path) / "Makefile"
        if mk.is_file():
            try:
                for line in mk.read_text(errors="ignore").splitlines():
                    m = re.match(r"^([a-zA-Z0-9_-]+):", line)
                    if m and not m.group(1).startswith(".") and len(tasks) < 10:
                        t = m.group(1)
                        tasks.append({"label": f"make {t}", "short": f"make {t}", "cmd": f"make {t}", "kind": "make"})
            except Exception:
                pass
        if (Path(self.path) / "Cargo.toml").is_file():
            tasks.extend([
                {"label": "cargo test", "short": "cargo test", "cmd": "cargo test", "kind": "cargo"},
                {"label": "cargo check", "short": "cargo check", "cmd": "cargo check", "kind": "cargo"},
            ])
        if (Path(self.path) / "pyproject.toml").is_file() or (Path(self.path) / "pytest.ini").is_file():
            tasks.append({"label": "pytest", "short": "pytest", "cmd": "pytest", "kind": "py"})
        if not tasks:
            tasks.append({"label": "git status", "short": "git status", "cmd": "git status -sb", "kind": "git"})
        return tasks[:8]

    def to_dict(self) -> dict:
        g = self.git_summary()
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "short_path": self.path.replace(str(Path.home()), "~"),
            "branch": g["branch"],
            "in_git": g["in_git"],
            "changed": g["changed"],
            "ins": g["ins"],
            "dels": g["dels"],
            "agents": {k: v.status() for k, v in self.ptys.items()},
        }

    def close(self):
        for p in self.ptys.values():
            p.close()


class MissionControlServer:
    def __init__(self, initial_dir: str):
        self.sessions: Dict[str, ProjectSession] = {}
        self.order: List[str] = []
        self.telemetry = SystemTelemetry()
        self._known_ports: Set[int] = set()
        self.add_session(initial_dir)

    def add_session(self, path: str) -> ProjectSession:
        abs_p = os.path.abspath(os.path.expanduser(path))
        for sid in self.order:
            if self.sessions[sid].path == abs_p:
                return self.sessions[sid]
        s = ProjectSession(abs_p)
        self.sessions[s.id] = s
        self.order.append(s.id)
        return s

    def remove_session(self, sid: str):
        if sid in self.sessions and len(self.order) > 1:
            self.sessions[sid].close()
            del self.sessions[sid]
            self.order.remove(sid)

    def get_session(self, sid: Optional[str]) -> Optional[ProjectSession]:
        if sid and sid in self.sessions:
            return self.sessions[sid]
        return self.sessions[self.order[0]] if self.order else None

    def close_all(self):
        for s in self.sessions.values():
            s.close()


# ── TREE, GRAPH, STATS, LOCALHOST ────────────────────────────────────────────
def build_tree(root: str, statuses: Dict[str, str], max_depth: int = 4, max_entries: int = 400) -> list:
    count = 0

    def walk(dir_path: str, rel_prefix: str, depth: int) -> list:
        nonlocal count
        if depth > max_depth or count >= max_entries:
            return []
        try:
            entries = sorted(os.scandir(dir_path), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return []

        items = []
        for e in entries:
            if count >= max_entries:
                break
            name = e.name
            if name in IGNORE_DIRS or (name.startswith(".") and name not in (".env", ".claude", ".cursor", ".github", ".gitignore")):
                continue
            rel = f"{rel_prefix}/{name}" if rel_prefix else name
            if e.is_dir(follow_symlinks=False):
                children = walk(e.path, rel, depth + 1)
                mod_cnt = sum(1 for k in statuses if k == rel or k.startswith(rel + "/"))
                count += 1
                items.append({"name": name, "path": rel, "type": "dir", "mod_count": mod_cnt, "children": children})
            elif e.is_file(follow_symlinks=False):
                st = statuses.get(rel, "")
                try:
                    mtime = e.stat().st_mtime
                except OSError:
                    mtime = 0
                count += 1
                items.append({"name": name, "path": rel, "type": "file", "status": st, "mtime": mtime})
        return items

    return walk(root, "", 0)


def build_repo_stats(root: str) -> dict:
    lang_bytes: Dict[str, int] = {}
    lang_colors: Dict[str, str] = {}
    total_files = 0
    total_loc = 0
    largest: List[Tuple[int, str]] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for fn in filenames:
            if fn.startswith("."):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            try:
                sz = os.path.getsize(full)
            except OSError:
                continue
            total_files += 1
            ext = os.path.splitext(fn)[1].lower()
            lname, lcol = EXT_LANG.get(ext, ("Other", "#565f89"))
            if sz < 2_000_000 and ext in EXT_LANG:
                lang_bytes[lname] = lang_bytes.get(lname, 0) + sz
                lang_colors[lname] = lcol
                try:
                    with open(full, "rb") as f:
                        data = f.read(300_000)
                    if b"\x00" not in data[:1024]:
                        lines = data.count(b"\n") + 1
                        total_loc += lines
                        largest.append((lines, rel))
                except OSError:
                    pass

    tot_b = max(1, sum(lang_bytes.values()))
    langs = [
        {"name": k, "color": lang_colors[k], "pct": round(100.0 * v / tot_b, 1), "kb": round(v / 1024.0, 1)}
        for k, v in sorted(lang_bytes.items(), key=lambda kv: -kv[1])[:7]
    ]
    largest.sort(reverse=True)

    # Git churn hotspots (last 30 commits)
    churn_raw = run_ok(["git", "log", "-n", "30", "--name-only", "--pretty=format:"], cwd=root)
    churn_cnt = Counter(l.strip() for l in churn_raw.splitlines() if l.strip())
    hotspots = [{"path": p, "commits": c} for p, c in churn_cnt.most_common(6)]

    # Recent commit velocity (last 14 days counts)
    dates_raw = run_ok(["git", "log", "-n", "60", "--date=short", "--pretty=format:%ad"], cwd=root)
    day_cnt = Counter(l.strip() for l in dates_raw.splitlines() if l.strip())
    commit_days = sorted(day_cnt.items())[-10:]

    return {
        "total_files": total_files,
        "total_loc": total_loc,
        "langs": langs,
        "largest": [{"path": p, "lines": n} for n, p in largest[:6]],
        "hotspots": hotspots,
        "commit_days": [{"day": d[5:], "count": c} for d, c in commit_days],
    }


def build_graph(root: str, statuses: Dict[str, str]) -> dict:
    nodes = []
    edges = []
    clusters: Dict[str, List[dict]] = {}
    all_files: List[dict] = []
    now = time.time()

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.startswith("."))
        if depth >= 4:
            dirnames[:] = []
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
            full = os.path.join(dirpath, fn)
            try:
                st_info = os.stat(full)
                mtime, size = st_info.st_mtime, st_info.st_size
            except OSError:
                continue
            top = "(root)" if "/" not in rel else rel.split("/")[0]
            gstat = statuses.get(rel, "")
            rec = {"path": rel, "name": fn, "cluster": top, "status": gstat, "mtime": mtime, "recent": (now - mtime) < 120, "size": size}
            all_files.append(rec)
            clusters.setdefault(top, []).append(rec)

    cluster_names = sorted(clusters.keys(), key=lambda c: (-sum(1 for f in clusters[c] if f["status"]), -len(clusters[c])))[:8]
    root_id = "__root__"
    nodes.append({"id": root_id, "label": os.path.basename(root) or "repo", "kind": "root", "cluster": root_id, "count": len(all_files), "status": "", "recent": False})

    kept_files: Dict[str, str] = {}
    for cname in cluster_names:
        cfiles = clusters[cname]
        cid = f"dir:{cname}"
        c_mod = sum(1 for f in cfiles if f["status"])
        c_rec = any(f["recent"] for f in cfiles)
        nodes.append({"id": cid, "label": f"{cname}/ ({len(cfiles)})" if cname != "(root)" else f"root ({len(cfiles)})", "kind": "cluster", "cluster": cname, "count": len(cfiles), "mod_count": c_mod, "status": "M" if c_mod > 0 else "", "recent": c_rec})
        edges.append({"from": root_id, "to": cid, "kind": "dir"})

        cfiles_sorted = sorted(cfiles, key=lambda f: (not bool(f["status"]), -f["mtime"]))[:7]
        for f in cfiles_sorted:
            fid = f"file:{f['path']}"
            kept_files[f["path"]] = fid
            nodes.append({"id": fid, "label": f["name"], "path": f["path"], "kind": "file", "cluster": cname, "status": f["status"], "recent": f["recent"], "mtime": f["mtime"], "size": f["size"]})
            edges.append({"from": cid, "to": fid, "kind": "contains"})

    imp_re = re.compile(r"""(?:from\s+['"]([^'"]+)['"]|import\s+['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\))""")
    base_map = {os.path.splitext(os.path.basename(p))[0]: fid for p, fid in kept_files.items()}
    for rel, fid in kept_files.items():
        if not rel.endswith((".js", ".ts", ".jsx", ".tsx", ".py", ".mjs", ".cjs")):
            continue
        try:
            text = open(os.path.join(root, rel), errors="ignore").read(12000)
        except OSError:
            continue
        for m in imp_re.finditer(text):
            target = m.group(1) or m.group(2) or m.group(3)
            if not target:
                continue
            dst = base_map.get(os.path.splitext(os.path.basename(target))[0])
            if dst and dst != fid:
                edges.append({"from": fid, "to": dst, "kind": "import"})

    arch_groups = [
        ("FRONTEND", "UI / Web / Styles", lambda p: p.endswith((".tsx", ".jsx", ".html", ".css", ".scss", ".vue", ".svelte"))),
        ("BACKEND", "API / Server / CLI", lambda p: any(k in p.lower() for k in ("api/", "server", "route", "bin/", "cmd/", "daemon", "worker")) or p.endswith((".py", ".go", ".rs", ".js", ".ts"))),
        ("DATA", "SQL / Schema / Config", lambda p: p.endswith((".sql", ".prisma", ".db", ".json", ".toml", ".yaml", ".yml")) or "migration" in p.lower()),
        ("DOCS & TESTS", "Docs / Specs / Tests", lambda p: p.endswith((".md", ".mdc")) or "test" in p.lower() or "doc" in p.lower()),
    ]
    arch = []
    used = set()
    for title, sub, pred in arch_groups:
        matched = [f for f in all_files if f["path"] not in used and pred(f["path"])]
        for f in matched:
            used.add(f["path"])
        if matched:
            mod_files = [f["path"] for f in matched if f["status"]]
            arch.append({
                "layer": title,
                "subtitle": sub,
                "count": len(matched),
                "mod_count": len(mod_files),
                "recent": any(f["recent"] for f in matched),
                "samples": [f["path"] for f in sorted(matched, key=lambda x: (not bool(x["status"]), -x["mtime"]))[:4]],
            })

    return {"total_files": len(all_files), "nodes": nodes, "edges": edges, "arch": arch}


def _pid_rss_mb(pid: int) -> Optional[int]:
    try:
        for l in open(f"/proc/{pid}/status"):
            if l.startswith("VmRSS:"):
                return int(int(l.split()[1]) / 1024)
    except OSError:
        return None
    return None


def scan_localhost() -> list:
    out = run_ok(["ss", "-tlnp"])
    seen = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        m = re.search(r":(\d+)$", parts[3])
        if not m:
            continue
        port = int(m.group(1))
        if port == SELF_PORT or port >= 32768:
            continue
        pm = re.search(r'users:\(\("([^"]+)",pid=(\d+)', line)
        proc = pm.group(1) if pm else "server"
        pid = int(pm.group(2)) if pm else None
        if (3000 <= port <= 9999) or port in (80, 443, 5432, 27017, 6379) or any(d in proc.lower() for d in DEV_PROCS):
            if port not in seen:
                tag = "Web"
                pl = proc.lower()
                if "next" in pl or port == 3000: tag = "Next / Node"
                elif "vite" in pl or port == 5173: tag = "Vite"
                elif "python" in pl or "uvicorn" in pl: tag = "Python"
                elif "postgres" in pl or port == 5432: tag = "Postgres"
                elif "mongo" in pl or port == 27017: tag = "MongoDB"
                elif "redis" in pl or port == 6379: tag = "Redis"
                seen[port] = {
                    "port": port,
                    "proc": proc,
                    "pid": pid,
                    "rss_mb": _pid_rss_mb(pid) if pid else None,
                    "tag": tag,
                    "url": f"http://127.0.0.1:{port}",
                }
    return [seen[p] for p in sorted(seen.keys())]


# ── HTTP / WS APPLICATION ────────────────────────────────────────────────────
def create_app(mc: MissionControlServer) -> web.Application:
    app = web.Application()

    async def index(_req):
        return web.FileResponse(STATIC_DIR / "index.html")

    async def api_telemetry(_req):
        snap = mc.telemetry.snapshot()
        active_ptys = sum(1 for s in mc.sessions.values() for p in s.ptys.values() if p.started and not p.exited)
        snap["active_ptys"] = active_ptys
        return web.json_response(snap)

    async def api_sessions(_req):
        return web.json_response({"sessions": [mc.sessions[sid].to_dict() for sid in mc.order]})

    async def api_add_session(req):
        data = await req.json()
        path = data.get("path", "").strip()
        if not path:
            return web.json_response({"error": "missing path"}, status=400)
        expanded = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(expanded):
            return web.json_response({"error": f"Not a directory: {expanded}"}, status=400)
        s = mc.add_session(expanded)
        return web.json_response({"session": s.to_dict()})

    async def api_delete_session(req):
        mc.remove_session(req.match_info["sid"])
        return web.json_response({"ok": True})

    async def api_browse_dirs(_req):
        home = Path.home()
        candidates = []
        for base in (home, home / "Projects"):
            if not base.is_dir():
                continue
            for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_dir() and not entry.name.startswith("."):
                    is_git = (entry / ".git").exists()
                    candidates.append((not is_git, entry.name.lower(), str(entry), is_git))
        candidates.sort()
        seen_p = set()
        dirs = []
        for _, _, p, is_git in candidates:
            if p in seen_p:
                continue
            seen_p.add(p)
            dirs.append({"path": p, "label": p.replace(str(home), "~"), "is_git": is_git})
            if len(dirs) >= 45:
                break
        return web.json_response({"dirs": dirs})

    async def api_tree(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"error": "no session"}, status=404)
        g = s.git_summary()
        return web.json_response({
            "root": s.name, "path": s.path, "branch": g["branch"],
            "changed": g["changed"], "ins": g["ins"], "dels": g["dels"],
            "tree": build_tree(s.path, g["statuses"]),
        })

    async def api_search(req):
        s = mc.get_session(req.query.get("session"))
        q = req.query.get("q", "").strip()
        if not s or len(q) < 2:
            return web.json_response({"matches": []})
        cmd = [
            "rg", "--no-heading", "--line-number", "--smart-case", "--max-count", "8",
            "--max-columns", "160", "--fixed-strings", "--", q, "."
        ]
        rc, out, _ = run_cmd(cmd, cwd=s.path, timeout=2.5)
        matches = []
        if rc in (0, 1):
            for line in out.splitlines()[:80]:
                parts = line.split(":", 2)
                if len(parts) == 3:
                    rel = parts[0].lstrip("./")
                    matches.append({"path": rel, "line": int(parts[1]), "text": parts[2].strip()})
        return web.json_response({"matches": matches})

    async def api_latest(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"file": None})
        g = s.git_summary()
        cands = []
        for rel, st in g["statuses"].items():
            full = os.path.join(s.path, rel)
            if os.path.isfile(full):
                try:
                    cands.append((os.path.getmtime(full), rel, st))
                except OSError:
                    pass
        if cands:
            cands.sort(reverse=True)
            mt, rel, st = cands[0]
            return web.json_response({"file": rel, "status": st, "mtime": mt})

        best = None
        for dirpath, dirnames, filenames in os.walk(s.path):
            rel_dir = os.path.relpath(dirpath, s.path)
            depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
            if depth >= 4:
                dirnames[:] = []
            for fn in filenames:
                if fn.startswith("."):
                    continue
                full = os.path.join(dirpath, fn)
                try:
                    mt = os.path.getmtime(full)
                    if best is None or mt > best[0]:
                        best = (mt, os.path.relpath(full, s.path), "clean")
                except OSError:
                    pass
        if best:
            return web.json_response({"file": best[1], "status": best[2], "mtime": best[0]})
        return web.json_response({"file": None})

    async def api_file(req):
        s = mc.get_session(req.query.get("session"))
        rel = req.query.get("path", "").lstrip("/")
        if not s or not rel:
            return web.json_response({"error": "bad request"}, status=400)
        full = os.path.abspath(os.path.join(s.path, rel))
        if not full.startswith(s.path + os.sep) and full != s.path:
            return web.json_response({"error": "forbidden"}, status=403)
        if not os.path.isfile(full):
            return web.json_response({"error": "not found"}, status=404)

        try:
            st_info = os.stat(full)
            with open(full, "rb") as f:
                raw = f.read(300_000)
            content = "(Binary file — preview omitted)" if b"\x00" in raw[:2048] else raw.decode("utf-8", errors="replace")
        except OSError as e:
            return web.json_response({"error": str(e)}, status=500)

        g = s.git_summary()
        status = g["statuses"].get(rel, "")
        diff = ""
        if g["in_git"]:
            diff = run_ok(["git", "diff", "--color=never", "--", rel], cwd=s.path)
            if not diff.strip():
                diff = run_ok(["git", "diff", "--cached", "--color=never", "--", rel], cwd=s.path)

        return web.json_response({
            "path": rel, "name": os.path.basename(rel), "ext": os.path.splitext(rel)[1].lower(),
            "status": status, "mtime": st_info.st_mtime, "size": st_info.st_size,
            "content": content, "diff": diff,
        })

    async def api_git(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"in_git": False})
        g = s.git_summary()
        commits = []
        if g["in_git"]:
            log_out = run_ok(["git", "log", "-n", "14", "--pretty=format:%h|%ar|%an|%s"], cwd=s.path)
            for l in log_out.splitlines():
                parts = l.split("|", 3)
                if len(parts) == 4:
                    commits.append({"hash": parts[0], "ago": parts[1], "author": parts[2], "msg": parts[3]})
        return web.json_response({
            "in_git": g["in_git"], "branch": g["branch"], "ins": g["ins"], "dels": g["dels"],
            "staged": g["staged"], "unstaged": g["unstaged"], "commits": commits,
        })

    async def api_git_show(req):
        s = mc.get_session(req.query.get("session"))
        h = req.query.get("hash", "")
        if not s or not re.match(r"^[0-9a-fA-F]{4,40}$", h):
            return web.json_response({"error": "invalid hash"}, status=400)
        out = run_ok(["git", "show", "--stat", "-p", "--color=never", h], cwd=s.path)
        return web.json_response({"hash": h, "diff": out[:180_000]})

    async def api_git_action(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"error": "no session"}, status=404)
        body = await req.json()
        act = body.get("action")
        rel = body.get("path", "")
        if act == "stage":
            cmd = ["git", "add", "--", rel] if rel else ["git", "add", "-A"]
        elif act == "unstage":
            cmd = ["git", "reset", "HEAD", "--", rel] if rel else ["git", "reset", "HEAD"]
        elif act == "discard" and rel:
            cmd = ["git", "checkout", "--", rel]
        elif act == "commit":
            msg = str(body.get("message", "")).strip()
            if not msg:
                return web.json_response({"error": "Empty commit message"}, status=400)
            cmd = ["git", "commit", "-m", msg]
        else:
            return web.json_response({"error": "invalid action"}, status=400)

        rc, out, err = run_cmd(cmd, cwd=s.path, timeout=5.0)
        if rc == 0:
            s.log_event("git", f"git {act} {rel or ''}".strip(), path=rel or None)
            return web.json_response({"ok": True, "output": out.strip()})
        return web.json_response({"ok": False, "error": (err or out).strip()}, status=400)

    async def api_stats(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({})
        return web.json_response(build_repo_stats(s.path))

    async def api_tasks(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"tasks": []})
        return web.json_response({"tasks": s.detect_tasks()})

    async def api_events(req):
        s = mc.get_session(req.query.get("session"))
        return web.json_response({"events": s.events if s else []})

    async def api_graph(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"nodes": [], "edges": [], "arch": [], "total_files": 0})
        g = s.git_summary()
        return web.json_response(build_graph(s.path, g["statuses"]))

    async def api_localhost(_req):
        servers = scan_localhost()
        cur_ports = {sv["port"] for sv in servers}
        cur_s = mc.get_session(None)
        if cur_s:
            for p in cur_ports - mc._known_ports:
                sv = next((x for x in servers if x["port"] == p), None)
                if sv:
                    cur_s.log_event("port", f"LOCALHOST :{p} ({sv['proc']}) ONLINE")
            for p in mc._known_ports - cur_ports:
                cur_s.log_event("port", f"LOCALHOST :{p} stopped")
        mc._known_ports = cur_ports
        return web.json_response({"servers": servers})

    async def api_kill_port(req):
        body = await req.json()
        pid = int(body.get("pid", 0))
        if pid > 1 and pid != os.getpid():
            try:
                os.kill(pid, signal.SIGTERM)
                s = mc.get_session(None)
                if s:
                    s.log_event("port", f"Sent SIGTERM to pid {pid}")
                return web.json_response({"ok": True})
            except OSError as e:
                return web.json_response({"error": str(e)}, status=400)
        return web.json_response({"error": "invalid pid"}, status=400)

    async def api_open_url(req):
        data = await req.json()
        url = str(data.get("url", ""))
        if url.startswith(("http://127.0.0.1:", "http://localhost:")):
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return web.json_response({"ok": True})
        return web.json_response({"error": "invalid url"}, status=400)

    async def api_open_ghostty(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"error": "no session"}, status=404)
        subprocess.Popen(["ghostty", f"--working-directory={s.path}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        s.log_event("sys", f"Opened Ghostty in {s.name}")
        return web.json_response({"ok": True})

    async def api_send_input(req):
        s = mc.get_session(req.query.get("session"))
        if not s:
            return web.json_response({"error": "no session"}, status=404)
        body = await req.json()
        agent = body.get("agent", "shell")
        text = str(body.get("text", ""))
        if agent not in s.ptys or not text:
            return web.json_response({"error": "bad args"}, status=400)
        p = s.ptys[agent]
        loop = asyncio.get_running_loop()
        if not p.started or p.exited:
            p.start(loop)
            await asyncio.sleep(0.25)
        p.write(text.encode("utf-8", errors="ignore"))
        s.log_event("run", f"Sent to {agent}: {text.strip()[:48]}")
        return web.json_response({"ok": True})

    async def ws_pty(req):
        sid = req.match_info["sid"]
        agent = req.match_info["agent"]
        s = mc.get_session(sid)
        if not s or agent not in s.ptys:
            return web.Response(status=404)

        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(req)

        p = s.ptys[agent]
        loop = asyncio.get_running_loop()
        if not p.started or p.exited:
            p.start(loop)

        p.clients.add(ws)
        if p.buffer:
            await ws.send_str(p.buffer.decode("utf-8", errors="replace"))

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    raw = msg.data
                    if raw.startswith("\x00"):
                        try:
                            ctrl = json.loads(raw[1:])
                            ctype = ctrl.get("type")
                            if ctype == "resize":
                                p.resize(int(ctrl.get("cols", 100)), int(ctrl.get("rows", 30)))
                            elif ctype == "restart":
                                p.start(loop)
                        except Exception:
                            pass
                    else:
                        p.write(raw.encode("utf-8", errors="ignore"))
                elif msg.type == WSMsgType.BINARY:
                    p.write(msg.data)
        finally:
            p.clients.discard(ws)
        return ws

    app.router.add_get("/", index)
    app.router.add_get("/api/telemetry", api_telemetry)
    app.router.add_get("/api/sessions", api_sessions)
    app.router.add_post("/api/sessions", api_add_session)
    app.router.add_delete("/api/sessions/{sid}", api_delete_session)
    app.router.add_get("/api/browse-dirs", api_browse_dirs)
    app.router.add_get("/api/tree", api_tree)
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/latest", api_latest)
    app.router.add_get("/api/file", api_file)
    app.router.add_get("/api/git", api_git)
    app.router.add_get("/api/git/show", api_git_show)
    app.router.add_post("/api/git/action", api_git_action)
    app.router.add_get("/api/stats", api_stats)
    app.router.add_get("/api/tasks", api_tasks)
    app.router.add_get("/api/events", api_events)
    app.router.add_get("/api/graph", api_graph)
    app.router.add_get("/api/localhost", api_localhost)
    app.router.add_post("/api/kill-port", api_kill_port)
    app.router.add_post("/api/open-url", api_open_url)
    app.router.add_post("/api/open-ghostty", api_open_ghostty)
    app.router.add_post("/api/send-input", api_send_input)
    app.router.add_get("/ws/pty/{sid}/{agent}", ws_pty)
    app.router.add_static("/static", STATIC_DIR)
    return app


async def start_server(initial_dir: str, port: int = 0):
    global SELF_PORT
    mc = MissionControlServer(initial_dir)
    app = create_app(mc)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    actual_port = site._server.sockets[0].getsockname()[1]
    SELF_PORT = actual_port
    return mc, runner, actual_port
