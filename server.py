#!/usr/bin/env python3
"""Mission Control v3 — hyper-nerdy async backend for GTK4/WebKitGTK cockpit."""

import argparse
import asyncio
import codecs
import fcntl
import gc
import json
import os
import pty
import re
import secrets
import shlex
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import termios
import threading
import time
import urllib.parse
import uuid
import webbrowser
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from aiohttp import WSMsgType, web

from harness import (
    AGENT_PRESETS,
    BUILTIN_AGENT_IDS,
    StateStore,
    StructuredBridge,
    VerifyRetryLoop,
    WorktreeManager,
    send_notification,
)
from persyst_bridge import PersystBridge, canonical_workspace_id, find_persyst_command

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
        self._lock = threading.Lock()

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

    @staticmethod
    def _normalize_temp_c(raw_val: int) -> Optional[float]:
        # Standard Linux reports millidegrees C (e.g. 45000); some ARM/Android
        # sensors report decidegrees C (450) or whole degrees C (45).
        if raw_val > 1000:
            val = raw_val / 1000.0
        elif raw_val > 150:
            val = raw_val / 10.0
        else:
            val = float(raw_val)
        return round(val, 1) if 5.0 < val < 125.0 else None

    def _read_temp(self) -> Optional[float]:
        # Prefer CPU/SoC thermal zones (x86_pkg_temp, coretemp, ARM cpu/soc/tsens/big/little)
        # and skip unreadable/permission-denied zones instead of aborting the scan.
        preferred = None
        fallback = None
        thermal_dir = Path("/sys/class/thermal")
        if thermal_dir.is_dir():
            try:
                zones = sorted(thermal_dir.glob("thermal_zone*"))
            except OSError:
                zones = []
            for tz in zones:
                try:
                    tname = (tz / "type").read_text(encoding="utf-8", errors="ignore").strip().lower()
                    raw = int((tz / "temp").read_text(encoding="utf-8", errors="ignore").strip())
                except Exception:
                    continue
                tval = self._normalize_temp_c(raw)
                if tval is None:
                    continue
                if any(k in tname for k in ("pkg", "x86", "cpu", "core", "soc", "tsens", "ap", "cluster", "big", "little", "kryo")):
                    preferred = tval if preferred is None else max(preferred, tval)
                elif fallback is None:
                    fallback = tval
        if preferred is not None:
            return preferred

        # Fallback: /sys/class/hwmon/hwmon*/temp*_input (common on ARM SBCs & Linux laptops)
        hwmon_dir = Path("/sys/class/hwmon")
        if hwmon_dir.is_dir():
            try:
                mons = sorted(hwmon_dir.glob("hwmon*"))
            except OSError:
                mons = []
            for hm in mons:
                try:
                    hname = (hm / "name").read_text(encoding="utf-8", errors="ignore").strip().lower() if (hm / "name").is_file() else ""
                    inputs = sorted(hm.glob("temp*_input"))
                except OSError:
                    continue
                for tin in inputs:
                    try:
                        raw = int(tin.read_text(encoding="utf-8", errors="ignore").strip())
                    except Exception:
                        continue
                    tval = self._normalize_temp_c(raw)
                    if tval is None:
                        continue
                    if any(k in hname for k in ("coretemp", "k10temp", "zenpower", "cpu", "soc", "thermal", "gpu")):
                        return tval
                    if fallback is None:
                        fallback = tval
        return fallback

    def _read_battery(self) -> Optional[dict]:
        ps_dir = Path("/sys/class/power_supply")
        if not ps_dir.is_dir():
            return None
        try:
            entries = sorted(ps_dir.iterdir())
        except OSError:
            return None

        best_primary = None
        best_other = None
        for bat in entries:
            try:
                name = bat.name.lower()
                if not (bat / "capacity").is_file():
                    continue
                ptype_f = bat / "type"
                if ptype_f.is_file():
                    ptype = ptype_f.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    if ptype and ptype != "battery":
                        continue
                # Skip peripheral batteries (Bluetooth mice/keyboards/styluses) if a main battery exists
                is_peripheral = name.startswith(("hid", "hidpp", "wacom", "ps-controller", "sony_controller"))
                cap = int((bat / "capacity").read_text(encoding="utf-8", errors="ignore").strip())
                status_f = bat / "status"
                status = status_f.read_text(encoding="utf-8", errors="ignore").strip() if status_f.is_file() else "Unknown"
                watts = None
                pnow = bat / "power_now"
                if pnow.is_file():
                    watts = round(abs(int(pnow.read_text(encoding="utf-8", errors="ignore").strip())) / 1_000_000.0, 1)
                else:
                    cnow = bat / "current_now"
                    vnow = bat / "voltage_now"
                    if cnow.is_file() and vnow.is_file():
                        cur = abs(int(cnow.read_text(encoding="utf-8", errors="ignore").strip()))
                        volt = abs(int(vnow.read_text(encoding="utf-8", errors="ignore").strip()))
                        # Standard sysfs is uA * uV / 1e12; some Android/ARM drivers report mA or mV
                        w = (cur * volt) / 1e12
                        if 0 < w < 0.05 and cur > 0 and volt > 0:
                            w = (cur * volt) / 1e9
                        if 0 <= w <= 250:
                            watts = round(w, 1)
                rec = {"pct": max(0, min(100, cap)), "status": status, "watts": watts}
                if not is_peripheral and (name.startswith("bat") or name in ("battery", "bms", "macsmc-battery") or "battery" in name):
                    best_primary = rec
                    break
                if not is_peripheral and best_other is None:
                    best_other = rec
            except Exception:
                continue
        return best_primary or best_other

    def _read_net_counters(self) -> Optional[Tuple[int, int]]:
        rx = tx = 0
        found = False
        try:
            for l in open("/proc/net/dev").read().splitlines()[2:]:
                if ":" not in l:
                    continue
                iface, rest = l.split(":", 1)
                iface = iface.strip()
                if iface == "lo":
                    continue
                vals = rest.split()
                if len(vals) >= 9:
                    rx += int(vals[0])
                    tx += int(vals[8])
                    found = True
        except OSError:
            found = False

        if found:
            return rx, tx

        # Fallback for ARM/Android/SELinux kernels where /proc/net/dev is restricted
        net_dir = Path("/sys/class/net")
        if net_dir.is_dir():
            try:
                for iface_dir in net_dir.iterdir():
                    if iface_dir.name == "lo":
                        continue
                    try:
                        rx_f = iface_dir / "statistics" / "rx_bytes"
                        tx_f = iface_dir / "statistics" / "tx_bytes"
                        if rx_f.is_file() and tx_f.is_file():
                            rx += int(rx_f.read_text(encoding="utf-8", errors="ignore").strip())
                            tx += int(tx_f.read_text(encoding="utf-8", errors="ignore").strip())
                            found = True
                    except Exception:
                        continue
            except OSError:
                pass
        return (rx, tx) if found else None

    def _read_net(self) -> Tuple[float, float]:
        now = time.time()
        counters = self._read_net_counters()
        if counters is None:
            return 0.0, 0.0
        rx, tx = counters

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
        with self._lock:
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
_ANSI_BYTES_RE = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_DEC_PRIVATE_MODE_RE = re.compile(rb"\x1b\[\?([0-9;]+)([hl])")
_TRACKED_DEC_MODES = (1, 25, 47, 1000, 1002, 1003, 1004, 1006, 1015, 1047, 1049, 2004)


class PtyProcess:
    def __init__(self, agent: str, cwd: str, on_event=None, on_complete=None, on_status=None, workspace_root: Optional[str] = None, command: Optional[str] = None, label: Optional[str] = None):
        self.agent = agent
        self.command = command.strip() if isinstance(command, str) and command.strip() else None
        self.label = label or ("Antigravity" if agent == "agy" else ("OpenCode" if agent == "opencode" else ("Shell" if agent == "shell" else agent.upper())))
        self.cwd = cwd
        self.workspace_root = os.path.abspath(workspace_root or cwd)
        self.on_event = on_event
        self.on_complete = on_complete
        self.on_status = on_status
        self.master_fd: Optional[int] = None
        self.pid: Optional[int] = None
        self.clients: Set[web.WebSocketResponse] = set()
        self.buffer = bytearray()
        self.max_buffer = 48_000
        self._buffer_truncated = False
        self._utf8_decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._dec_modes: Dict[int, bool] = {}
        self._mode_tail = b""
        self._nudge_handle = None
        self.last_output = 0.0
        self._last_real_output = 0.0
        self.started_at = 0.0
        self.work_started_at = 0.0
        self._prompt_sent_at = 0.0
        self._last_resize_at = 0.0
        self.started = False
        self.exited = False
        self.exit_code: Optional[int] = None
        self.cols = 100
        self.rows = 30
        self._resize_seq = 0
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._awaiting_response = False
        self._was_working = False
        self._idle_notified = True
        self._visible_bytes = 0
        self._last_reported_status = "stopped"

    @property
    def in_alt_screen(self) -> bool:
        return bool(self._dec_modes.get(1049) or self._dec_modes.get(1047) or self._dec_modes.get(47))

    def _update_dec_modes(self, data: bytes):
        chunk = self._mode_tail + data
        last_end = 0
        for m in _DEC_PRIVATE_MODE_RE.finditer(chunk):
            enabled = m.group(2) == b"h"
            for part in m.group(1).split(b";"):
                if not part:
                    continue
                try:
                    code = int(part)
                except ValueError:
                    continue
                if code in _TRACKED_DEC_MODES:
                    self._dec_modes[code] = enabled
            last_end = m.end()
        # Retain a small tail if a DEC private mode escape is split across os.read() calls.
        rem = chunk[last_end:]
        esc_idx = rem.rfind(b"\x1b")
        if esc_idx != -1 and (len(rem) - esc_idx) <= 24:
            self._mode_tail = rem[esc_idx:]
        else:
            self._mode_tail = b""

    def mode_restore_sequence(self) -> str:
        """Build escape sequence restoring active DEC private modes for a reconnecting client."""
        parts: List[str] = []
        for alt in (1049, 1047, 47):
            if self._dec_modes.get(alt):
                parts.append(f"\x1b[?{alt}h")
                break
        for code in (1, 1000, 1002, 1003, 1004, 1006, 1015, 2004):
            if self._dec_modes.get(code):
                parts.append(f"\x1b[?{code}h")
        if self._dec_modes.get(25) is False:
            parts.append("\x1b[?25l")
        return "".join(parts)

    def replay_text(self) -> str:
        """Decode buffered main-screen output cleanly without mid-UTF-8 garbage."""
        if not self.buffer:
            return ""
        raw = bytes(self.buffer)
        if self._buffer_truncated:
            idx = 0
            n = len(raw)
            while idx < n and (raw[idx] & 0xC0) == 0x80:
                idx += 1
            raw = raw[idx:]
        return raw.decode("utf-8", errors="replace")

    def set_cwd(self, new_cwd: str):
        self.cwd = os.path.abspath(new_cwd)

    def _emit_status(self, st: str):
        if st != self._last_reported_status:
            self._last_reported_status = st
            if self.on_status:
                self.on_status(self.agent, st)

    def status(self) -> str:
        if not self.started:
            return "stopped"
        if self.exited:
            self._emit_status("exited")
            return "exited"
        now = time.time()
        if self._awaiting_response:
            if self._was_working:
                if (now - self._last_real_output) < 4.0:
                    self._emit_status("working")
                    return "working"
                # Agent finished streaming and settled -> fire completion ONCE, then disarm!
                should_notify = (
                    not self._idle_notified
                    and (now - self._prompt_sent_at) >= 3.0
                    and self.agent != "shell"
                )
                self._awaiting_response = False
                self._was_working = False
                self._idle_notified = True
                self.work_started_at = 0.0
                self._visible_bytes = 0
                if should_notify and self.on_complete:
                    self.on_complete(self.agent, "idle")
                self._emit_status("idle")
                return "idle"
            # Waiting for model's first visible tokens after prompt submit
            if (now - self._prompt_sent_at) < 45.0:
                self._emit_status("working")
                return "working"
            # Timed out with no substantial output (e.g. empty Enter) -> disarm silently
            self._awaiting_response = False
            self._idle_notified = True
            self._visible_bytes = 0
        self._emit_status("idle")
        return "idle"

    def _build_command(self) -> List[str]:
        sh = shutil.which("zsh") or shutil.which("bash") or "/bin/sh"
        if self.agent == "agy":
            return [sh, "-ic", f"clear; agy; exec {sh}"]
        if self.agent == "opencode":
            return [sh, "-ic", f"clear; opencode; exec {sh}"]
        if self.agent == "shell":
            return [sh, "-i"]
        if self.command:
            return [sh, "-ic", f"clear; {self.command}; exec {sh}"]
        return [sh, "-i"]

    def start(self, loop: asyncio.AbstractEventLoop, force: bool = False):
        if not force and self.started and not self.exited:
            return
        self.close()
        self._loop = loop
        master_fd, slave_fd = pty.openpty()
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.rows, self.cols, 0, 0))

        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["MC_QUIET"] = "1"
        env["TERM_PROGRAM"] = "xterm.js"
        if not env.get("LANG") or "utf" not in env.get("LANG", "").lower():
            env["LANG"] = "C.UTF-8"
        env["SCOPEKEEP_WORKSPACE_ROOT"] = self.workspace_root
        env["PERSYST_WORKSPACE_ROOT"] = self.workspace_root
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
        now = time.time()
        self.started_at = now
        self.last_output = now
        self._last_real_output = 0.0
        self.work_started_at = 0.0
        self._prompt_sent_at = 0.0
        self._awaiting_response = False
        self._was_working = False
        self._idle_notified = True
        self._visible_bytes = 0
        self.buffer.clear()
        self._buffer_truncated = False
        self._utf8_decoder.reset()
        self._dec_modes.clear()
        self._mode_tail = b""
        if self._nudge_handle is not None:
            try:
                self._nudge_handle.cancel()
            except Exception:
                pass
            self._nudge_handle = None
        loop.add_reader(master_fd, self._on_readable)
        self._emit_status("idle")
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
        self.last_output = now
        if self._awaiting_response and (now - self._last_resize_at) > 1.2:
            stripped = _ANSI_BYTES_RE.sub(b"", data)
            vis_len = len(stripped.strip())
            if vis_len > 0:
                self._last_real_output = now
                self._visible_bytes += vis_len
                if self._visible_bytes >= 32 and not self._was_working:
                    self._was_working = True
                    self.work_started_at = now
                    self._emit_status("working")
                    if self.on_event:
                        self.on_event("agent", f"{self.agent.upper()} streaming output")
        self._update_dec_modes(data)
        self.buffer.extend(data)
        if len(self.buffer) > self.max_buffer:
            del self.buffer[: len(self.buffer) - self.max_buffer]
            self._buffer_truncated = True

        text = self._utf8_decoder.decode(data, final=False)
        if not text:
            return
        for ws in list(self.clients):
            if not ws.closed:
                lock = getattr(ws, "_mc_send_lock", None)
                if lock is None:
                    lock = asyncio.Lock()
                    ws._mc_send_lock = lock
                asyncio.ensure_future(self._send_safe(ws, text, lock))

    async def _send_safe(self, ws: web.WebSocketResponse, text: str, lock: asyncio.Lock):
        try:
            async with lock:
                if not ws.closed:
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
            for _ in range(5):
                try:
                    wpid, st = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    wpid, st = self.pid, 0
                if wpid == self.pid:
                    if os.WIFEXITED(st):
                        self.exit_code = os.WEXITSTATUS(st)
                    break
                time.sleep(0.005)
        self.exited = True
        self._emit_status("exited")
        if self.on_event:
            self.on_event("agent", f"{self.agent.upper()} exited (code {self.exit_code})")
        if self.on_complete and self.agent != "shell":
            self.on_complete(self.agent, "exited")
        msg = "\r\n\x1b[38;2;224;175;104m[Session exited — click Restart to relaunch]\x1b[0m\r\n"
        for ws in list(self.clients):
            if not ws.closed:
                lock = getattr(ws, "_mc_send_lock", None)
                if lock is None:
                    lock = asyncio.Lock()
                    ws._mc_send_lock = lock
                asyncio.ensure_future(self._send_safe(ws, msg, lock))

    def write(self, data: bytes):
        if self.master_fd is not None and not self.exited:
            now = time.time()
            # Arm turn-completion tracking ONLY when user actually submits input (Enter)
            if (b"\r" in data or b"\n" in data) and (now - self.started_at) > 1.5 and self.agent != "shell":
                self._awaiting_response = True
                self._prompt_sent_at = now
                self._last_real_output = now
                self._visible_bytes = 0
                self._was_working = False
                self._idle_notified = False
                self._emit_status("working")
            try:
                os.write(self.master_fd, data)
            except OSError:
                pass

    def resize(self, cols: int, rows: int):
        cols = max(20, min(cols, 400))
        rows = max(5, min(rows, 150))
        self._resize_seq += 1
        if self._nudge_handle is not None:
            try:
                self._nudge_handle.cancel()
            except Exception:
                pass
            self._nudge_handle = None
        if cols == self.cols and rows == self.rows:
            return
        self.cols = cols
        self.rows = rows
        self._last_resize_at = time.time()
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

    def nudge_repaint(self):
        """Resize by one column and back to force a full TUI repaint.

        OpenTUI (OpenCode) ignores same-size SIGWINCH but repaints the whole
        screen when the terminal size actually changes.
        """
        if self.master_fd is None or self.exited or self._loop is None:
            return
        if self._nudge_handle is not None:
            try:
                self._nudge_handle.cancel()
            except Exception:
                pass
            self._nudge_handle = None
        cols, rows = self.cols, self.rows
        nudge_cols = cols - 1 if cols > 20 else cols + 1
        self.resize(nudge_cols, rows)
        seq = self._resize_seq

        def _restore():
            self._nudge_handle = None
            # A client resize after the nudge wins; never restore a stale size.
            if self.master_fd is not None and not self.exited and self._resize_seq == seq:
                self.resize(cols, rows)

        try:
            self._nudge_handle = self._loop.call_later(0.09, _restore)
        except RuntimeError:
            pass

    def restart(self, loop: asyncio.AbstractEventLoop, cols: Optional[int] = None, rows: Optional[int] = None):
        """Force-close any running process and spawn a fresh PTY cleanly."""
        if cols is not None:
            self.cols = max(20, min(int(cols), 400))
        if rows is not None:
            self.rows = max(5, min(int(rows), 150))
        self.start(loop, force=True)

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
            pid = self.pid
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except Exception:
                try:
                    os.kill(pid, signal.SIGTERM)
                except Exception:
                    pass
            # Bounded reap so closing a session does not leave zombie shells.
            reaped = False
            for _ in range(15):
                try:
                    wpid, _ = os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    reaped = True
                    break
                if wpid == pid:
                    reaped = True
                    break
                time.sleep(0.01)
            if not reaped:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                except Exception:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except Exception:
                        pass
                try:
                    os.waitpid(pid, 0)
                except Exception:
                    pass
            self.pid = None
        self.exited = True


# ── PROJECT SESSION ──────────────────────────────────────────────────────────
class ProjectSession:
    def __init__(self, path: str, on_notify=None, on_broadcast=None, get_active_tokens=None, custom_agents: Optional[List[dict]] = None):
        self.id = uuid.uuid4().hex[:8]
        self.path = os.path.abspath(os.path.expanduser(path))
        self.name = os.path.basename(self.path) or "root"
        self.created_at = time.time()
        self.events: List[dict] = []
        self._last_mtimes: Dict[str, float] = {}
        self._known_statuses: Dict[str, str] = {}
        self._git_initialized = False
        self._last_head = ""
        self._last_branch = ""
        self._git_lock = threading.Lock()
        self._git_cache: Optional[dict] = None
        self._git_cache_at = 0.0
        self._git_gen = 0
        self._on_notify = on_notify
        self._on_broadcast = on_broadcast
        self._get_active_tokens = get_active_tokens or (lambda: 0)
        self.worktrees = WorktreeManager(self.path)
        self.persyst = PersystBridge(self.path)
        self.log_event("sys", f"Opened workspace {self.name}")
        self.ptys: Dict[str, PtyProcess] = {
            "agy": PtyProcess("agy", self.path, on_event=self.log_event, on_complete=self._on_agent_complete, on_status=self._on_agent_status, workspace_root=self.path, label="Antigravity"),
            "opencode": PtyProcess("opencode", self.path, on_event=self.log_event, on_complete=self._on_agent_complete, on_status=self._on_agent_status, workspace_root=self.path, label="OpenCode"),
            "shell": PtyProcess("shell", self.path, on_event=self.log_event, on_status=self._on_agent_status, workspace_root=self.path, label="Shell"),
        }
        for rec in (custom_agents or []):
            self.ensure_custom_agent(rec)
        self.harness_loop = VerifyRetryLoop(
            get_cwd=lambda ag: self.ptys[ag].cwd if ag in self.ptys else self.path,
            send_prompt=self.send_agent_prompt,
            get_agent_status=lambda ag: self.ptys[ag].status() if ag in self.ptys else "stopped",
            get_active_tokens=self._get_active_tokens,
            on_event=self.log_event,
            on_notify=self._fire_notify,
            recall_memory=self.recall_persyst_context,
        )

    def ensure_custom_agent(self, rec: dict):
        aid = str(rec.get("id") or "").strip().lower()
        cmd = str(rec.get("command") or "").strip()
        lbl = str(rec.get("label") or aid).strip()
        if not aid or not cmd or aid in BUILTIN_AGENT_IDS:
            return
        if aid not in self.ptys:
            self.ptys[aid] = PtyProcess(
                aid,
                self.path,
                on_event=self.log_event,
                on_complete=self._on_agent_complete,
                on_status=self._on_agent_status,
                workspace_root=self.path,
                command=cmd,
                label=lbl,
            )

    def remove_custom_agent(self, agent_id: str):
        aid = str(agent_id or "").strip().lower()
        if aid in BUILTIN_AGENT_IDS:
            return
        p = self.ptys.pop(aid, None)
        if p is not None:
            p.close()

    async def recall_persyst_context(self, query: str, max_tokens: int = 1600, agent_id: str = "mission-control") -> str:
        if not self.persyst.installed or not self.persyst.db_path().is_file():
            return ""
        try:
            res = await self.persyst.call_tool(
                "get_optimized_context",
                {"query": query[:280], "max_tokens": max_tokens, "agent_id": agent_id},
                timeout=4.0,
            )
            if isinstance(res, dict):
                mems = res.get("memories") or []
                if mems and res.get("context"):
                    return str(res["context"]).strip()
        except Exception:
            pass
        return ""

    def _fire_notify(self, title: str, body: str, kind: str = "agent", path: Optional[str] = None):
        if self._on_notify:
            self._on_notify(title, body, kind=kind, session_id=self.id, path=path)

    def _on_agent_status(self, agent: str, status: str):
        if self._on_broadcast:
            self._on_broadcast("agent_status", {"session_id": self.id, "agent": agent, "status": status})

    def _on_agent_complete(self, agent: str, reason: str):
        p = self.ptys.get(agent)
        label = p.label if p else ("Antigravity" if agent == "agy" else ("OpenCode" if agent == "opencode" else agent.upper()))
        msg = f"{label} finished turn in {self.name}" if reason == "idle" else f"{label} exited in {self.name}"
        self.log_event("agent", msg)
        self._fire_notify(f"Mission Control — {label}", msg, kind="agent")

    async def send_agent_prompt(self, agent: str, text: str):
        if agent not in self.ptys:
            return
        p = self.ptys[agent]
        loop = asyncio.get_running_loop()
        if not p.started or p.exited:
            p.start(loop)
            await asyncio.sleep(0.35)
        p.write((text.rstrip("\r\n") + "\r").encode("utf-8", errors="ignore"))

    def log_event(self, kind: str, msg: str, path: Optional[str] = None):
        ev = {
            "ts": time.strftime("%H:%M:%S"),
            "epoch": time.time(),
            "kind": kind,
            "msg": msg,
            "path": path,
        }
        self.events.insert(0, ev)
        if len(self.events) > 80:
            self.events = self.events[:80]
        if self._on_broadcast:
            self._on_broadcast("event", {"session_id": self.id, "event": ev})

    def invalidate_git(self):
        """Force the next git_summary() call to hit the filesystem."""
        self._git_gen += 1
        self._git_cache = None
        self._git_cache_at = 0.0

    def git_summary(self) -> dict:
        # The cockpit polls git status from several endpoints at once. A short
        # coalescing cache keeps one `git status` per tick instead of four.
        with self._git_lock:
            now = time.time()
            if self._git_cache is not None and (now - self._git_cache_at) < 0.9:
                return self._git_cache
            generation = self._git_gen
            result = self._git_summary_uncached()
            if generation == self._git_gen:
                self._git_cache = result
                self._git_cache_at = time.time()
            return result

    def _git_summary_uncached(self) -> dict:
        in_git = run_ok(["git", "rev-parse", "--is-inside-work-tree"], cwd=self.path).strip() == "true"
        if not in_git:
            return {"in_git": False, "branch": "", "changed": 0, "ins": 0, "dels": 0, "statuses": {}, "staged": [], "unstaged": []}
        branch = run_ok(["git", "branch", "--show-current"], cwd=self.path).strip() or "detached"
        head = run_ok(["git", "rev-parse", "--short", "HEAD"], cwd=self.path).strip()
        porcelain = run_ok(["git", "status", "--porcelain=v1", "-uall"], cwd=self.path)
        statuses: Dict[str, str] = {}
        staged = []
        unstaged = []
        changed_files: List[str] = []
        max_mtime = 0.0
        untracked_ins = 0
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

            # Detect live file creations & modifications for timeline and live push
            full = os.path.join(self.path, rel)
            if os.path.isfile(full):
                try:
                    st_info = os.stat(full)
                    mt = st_info.st_mtime
                    if mt > max_mtime:
                        max_mtime = mt
                    prev = self._last_mtimes.get(rel)
                    prev_st = self._known_statuses.get(rel)
                    if self._git_initialized:
                        if prev_st is None:
                            changed_files.append(rel)
                            self.log_event("file", f"{'NEW' if code == '??' else 'MOD'} {rel}", path=rel)
                        elif prev is not None and mt > prev + 0.15:
                            changed_files.append(rel)
                            self.log_event("file", f"{'NEW' if code == '??' else 'MOD'} {rel}", path=rel)
                    self._last_mtimes[rel] = mt
                    if code == "??" and st_info.st_size < 250_000:
                        with open(full, "rb") as uf:
                            chunk = uf.read(250_000)
                        if b"\x00" not in chunk[:1024]:
                            untracked_ins += chunk.count(b"\n") + (1 if chunk and not chunk.endswith(b"\n") else 0)
                except OSError:
                    pass

        if self._git_initialized:
            if head and self._last_head and head != self._last_head:
                self.log_event("git", f"HEAD moved to {head} ({branch})")
            elif branch and self._last_branch and branch != self._last_branch:
                self.log_event("git", f"Switched branch → {branch}")
        self._known_statuses = dict(statuses)
        self._last_head = head
        self._last_branch = branch
        self._git_initialized = True

        # Include BOTH staged and unstaged changes against HEAD (fallback when repo has no HEAD)
        stat = run_ok(["git", "diff", "HEAD", "--shortstat"], cwd=self.path).strip() if head else run_ok(["git", "diff", "--cached", "--shortstat"], cwd=self.path).strip()
        ins = (int(m.group(1)) if (m := re.search(r"(\d+) insertion", stat)) else 0) + untracked_ins
        dels = int(m.group(1)) if (m := re.search(r"(\d+) deletion", stat)) else 0
        return {
            "in_git": True,
            "branch": branch,
            "head": head,
            "changed": len(statuses),
            "ins": ins,
            "dels": dels,
            "max_mtime": max_mtime,
            "changed_files": changed_files,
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
            "statuses": g["statuses"],
            "agents": {k: v.status() for k, v in self.ptys.items()},
            "agent_cwds": {k: v.cwd for k, v in self.ptys.items()},
            "loop_state": self.harness_loop.state,
        }

    def restart(self, loop: asyncio.AbstractEventLoop, cols: Optional[int] = None, rows: Optional[int] = None):
        """Force-close any running process and spawn a fresh PTY cleanly."""
        if cols is not None:
            self.cols = max(20, min(int(cols), 400))
        if rows is not None:
            self.rows = max(5, min(int(rows), 150))
        self.start(loop, force=True)

    def close(self):
        self.harness_loop.stop()
        self.persyst.close_sync()
        for p in self.ptys.values():
            p.close()


class MissionControlServer:
    def __init__(self, initial_dir: str, restore_saved: bool = True, state_path: Optional[Path] = None):
        self.auth_token = secrets.token_urlsafe(24)
        self.store = StateStore(path=state_path)
        self.bridge = StructuredBridge()
        self.sessions: Dict[str, ProjectSession] = {}
        self.order: List[str] = []
        self.telemetry = SystemTelemetry()
        self.tokens = TokenTracker()
        self.mcp = McpHub()
        self._known_ports: Set[int] = set()
        self._ports_initialized = False
        self.notify_seq = 0
        self.last_notification: Optional[dict] = None
        self.notifications: List[dict] = []
        self.live_clients: Set[web.WebSocketResponse] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._watcher_task: Optional[asyncio.Task] = None
        self._session_git_sigs: Dict[str, tuple] = {}
        self.add_session(initial_dir, persist=False)
        if restore_saved:
            for sp in self.store.saved_sessions():
                if os.path.isdir(sp):
                    self.add_session(sp, persist=False)
        self._persist_sessions()

    def broadcast(self, msg_type: str, payload: dict):
        """Push a real-time JSON message to all connected /ws/live UI clients."""
        if not self.live_clients:
            return
        raw = json.dumps({"type": msg_type, **payload})
        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return

        def _dispatch():
            for ws in list(self.live_clients):
                if ws.closed:
                    self.live_clients.discard(ws)
                    continue
                asyncio.ensure_future(self._send_live_safe(ws, raw))

        try:
            running = asyncio.get_running_loop()
            if running is loop:
                _dispatch()
                return
        except RuntimeError:
            pass
        try:
            loop.call_soon_threadsafe(_dispatch)
        except Exception:
            pass

    async def _send_live_safe(self, ws: web.WebSocketResponse, raw: str):
        try:
            await ws.send_str(raw)
        except Exception:
            self.live_clients.discard(ws)

    def _notify(self, title: str, body: str, kind: str = "info", session_id: Optional[str] = None, path: Optional[str] = None):
        self.notify_seq += 1
        rec = {
            "seq": self.notify_seq,
            "title": title,
            "body": body,
            "kind": kind,
            "session_id": session_id,
            "path": path,
            "ts": time.strftime("%H:%M:%S"),
            "epoch": time.time(),
        }
        self.last_notification = rec
        self.notifications.insert(0, rec)
        if len(self.notifications) > 40:
            self.notifications = self.notifications[:40]
        if self.store.notifications_enabled():
            send_notification(title, body)
        self.broadcast("notify", {"notification": rec})

    def start_watcher(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        if self._watcher_task is None or self._watcher_task.done():
            self._watcher_task = loop.create_task(self._live_watch_loop())

    def stop_watcher(self):
        if self._watcher_task and not self._watcher_task.done():
            self._watcher_task.cancel()
        self._watcher_task = None

    async def _live_watch_loop(self):
        tick = 0
        try:
            while True:
                tick += 1
                # 1. Tick every PTY status so working -> idle transitions & notifications fire promptly
                for sid in list(self.order):
                    s = self.sessions.get(sid)
                    if not s:
                        continue
                    for p in s.ptys.values():
                        p.status()

                # 2. Check git + modified file markers (active/first session every ~1.2s, others every ~6s)
                for idx_s, sid in enumerate(list(self.order)):
                    if idx_s > 0 and (tick % 5 != 0):
                        continue
                    s = self.sessions.get(sid)
                    if not s:
                        continue
                    g = await asyncio.to_thread(s.git_summary)
                    sig = (
                        g.get("branch", ""),
                        g.get("head", ""),
                        g.get("ins", 0),
                        g.get("dels", 0),
                        round(float(g.get("max_mtime", 0.0)), 2),
                        tuple(sorted((g.get("statuses") or {}).items())),
                    )
                    prev = self._session_git_sigs.get(sid)
                    if prev != sig:
                        self._session_git_sigs[sid] = sig
                        if prev is not None:
                            self.broadcast("git_update", {
                                "session_id": sid,
                                "branch": g.get("branch", ""),
                                "in_git": g.get("in_git", False),
                                "changed": g.get("changed", 0),
                                "ins": g.get("ins", 0),
                                "dels": g.get("dels", 0),
                                "statuses": g.get("statuses", {}),
                                "changed_files": g.get("changed_files", []),
                            })

                # 3. Localhost dev server watcher (~every 3.6s) with live notifications
                if tick % 3 == 0:
                    servers = await asyncio.to_thread(scan_localhost)
                    cur_ports = {sv["port"] for sv in servers}
                    if self._ports_initialized and cur_ports != self._known_ports:
                        cur_s = self.get_session(None)
                        for port in sorted(cur_ports - self._known_ports):
                            sv = next((x for x in servers if x["port"] == port), None)
                            if sv:
                                msg = f"LOCALHOST :{port} ({sv['proc']}) ONLINE"
                                if cur_s:
                                    cur_s.log_event("port", msg)
                                self._notify("Dev Server Online", f":{port} ({sv['proc']}) is listening", kind="port", session_id=cur_s.id if cur_s else None)
                        for port in sorted(self._known_ports - cur_ports):
                            if cur_s:
                                cur_s.log_event("port", f"LOCALHOST :{port} stopped")
                        self.broadcast("localhost_update", {"servers": servers})
                    self._known_ports = cur_ports
                    self._ports_initialized = True

                # 4. Reap idle Persyst Node subprocesses (3 min idle) + compact Python heap (~every 30s)
                if tick % 25 == 0:
                    for sid in list(self.order):
                        s = self.sessions.get(sid)
                        if s:
                            await s.persyst.reap_if_idle(180.0)
                    gc.collect()

                await asyncio.sleep(1.2)
        except asyncio.CancelledError:
            pass

    def _persist_sessions(self):
        paths = [self.sessions[sid].path for sid in self.order if sid in self.sessions]
        active = paths[0] if paths else ""
        self.store.set_sessions(paths, active)

    def add_session(self, path: str, persist: bool = True) -> ProjectSession:
        abs_p = os.path.abspath(os.path.expanduser(path))
        for sid in self.order:
            if self.sessions[sid].path == abs_p:
                return self.sessions[sid]
        s = ProjectSession(
            abs_p,
            on_notify=self._notify,
            on_broadcast=self.broadcast,
            get_active_tokens=lambda p=abs_p: self.tokens.snapshot(p).get("total_24h", 0),
            custom_agents=self.store.get_agents(),
        )
        self.sessions[s.id] = s
        self.order.append(s.id)
        if persist:
            self._persist_sessions()
        return s

    def remove_session(self, sid: str):
        if sid in self.sessions and len(self.order) > 1:
            self.sessions[sid].close()
            del self.sessions[sid]
            self.order.remove(sid)
            self._session_git_sigs.pop(sid, None)
            self._persist_sessions()

    def get_session(self, sid: Optional[str]) -> Optional[ProjectSession]:
        # A provided session id must match exactly. Fall back to the first
        # project only when the caller omitted the id entirely.
        if sid is not None:
            return self.sessions.get(sid)
        return self.sessions[self.order[0]] if self.order else None

    def close_all(self):
        self.stop_watcher()
        for s in self.sessions.values():
            s.close()


# ── TREE, GRAPH, STATS, LOCALHOST ────────────────────────────────────────────
def build_tree(root: str, statuses: Dict[str, str], max_depth: int = 4, max_entries: int = 400) -> Tuple[list, bool]:
    count = 0
    truncated = False

    def walk(dir_path: str, rel_prefix: str, depth: int) -> list:
        nonlocal count, truncated
        if depth > max_depth or count >= max_entries:
            truncated = True
            return []
        try:
            entries = sorted(os.scandir(dir_path), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return []

        items = []
        for e in entries:
            if count >= max_entries:
                truncated = True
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

    tree = walk(root, "", 0)
    if count >= max_entries:
        truncated = True
    return tree, truncated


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


def build_architectures(root: str, statuses: Dict[str, str], mcp_servers: List[dict], localhost_servers: List[dict]) -> dict:
    """Deep codebase architecture blueprint: entrypoints, API routes, modules/classes, dependencies, data & runtime services."""
    entrypoints: List[dict] = []
    routes: List[dict] = []
    modules: List[dict] = []
    data_assets: List[dict] = []
    file_texts: Dict[str, str] = {}

    route_res = [
        re.compile(r"""add_(get|post|put|delete|patch)\(\s*['"]([^'"]+)['"]""", re.I),
        re.compile(r"""@(?:app|router)\.(get|post|put|delete|patch|route|websocket)\(\s*['"]([^'"]+)['"]""", re.I),
        re.compile(r"""\b(?:app|router)\.(get|post|put|delete|patch|use)\(\s*['"](/[^'"]*)['"]""", re.I),
        re.compile(r"""export\s+(?:async\s+)?function\s+(GET|POST|PUT|DELETE|PATCH)\b"""),
    ]
    class_re = re.compile(r"""^\s*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_][A-Za-z0-9_]*)""", re.M)
    func_re = re.compile(r"""^\s*(?:async\s+def|def|export\s+(?:async\s+)?function)\s+([A-Za-z_][A-Za-z0-9_]*)""", re.M)
    imp_re = re.compile(r"""(?:from\s+['".]*([A-Za-z0-9_./-]+)['"]?\s+import|import\s+([A-Za-z0-9_.-]+)|from\s+['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\))""")

    code_exts = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs")
    entry_names = {"app.py", "server.py", "main.py", "index.js", "index.ts", "main.ts", "main.go", "main.rs", "index.html", "manage.py", "cli.py"}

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
            ext = os.path.splitext(fn)[1].lower()
            st = statuses.get(rel, "")
            try:
                sz = os.path.getsize(full)
            except OSError:
                continue

            if fn.lower() in entry_names or rel.startswith(("bin/", "cmd/")) or "route." in fn.lower():
                kind = "UI" if ext in (".html", ".tsx", ".jsx") else ("CLI" if rel.startswith(("bin/", "cmd/")) else "Entry")
                entrypoints.append({"path": rel, "name": fn, "kind": kind, "status": st})

            if ext in (".sql", ".prisma", ".db", ".sqlite", ".sqlite3", ".json", ".toml", ".yaml", ".yml") or "schema" in fn.lower() or "migration" in rel.lower():
                if len(data_assets) < 16 and fn not in ("package-lock.json", "tsconfig.json"):
                    data_assets.append({"path": rel, "name": fn, "ext": ext.lstrip(".") or "cfg", "status": st})

            if ext in code_exts and sz < 500_000:
                try:
                    txt = open(full, encoding="utf-8", errors="ignore").read(500_000)
                except OSError:
                    continue
                file_texts[rel] = txt
                classes = [m.group(1) for m in class_re.finditer(txt)][:6]
                funcs = [m.group(1) for m in func_re.finditer(txt) if not m.group(1).startswith("_")][:6]
                loc = txt.count("\n") + 1

                # Detect routes
                for rpat in route_res:
                    for m in rpat.finditer(txt):
                        if len(routes) >= 80:
                            break
                        if m.lastindex and m.lastindex >= 2:
                            method = m.group(1).upper()
                            rpath = m.group(2)
                        else:
                            method = m.group(1).upper()
                            rpath = "/" + rel.rsplit("/", 1)[0]
                        routes.append({"method": method, "route": rpath, "path": rel, "ws": rpath.startswith("/ws") or method == "WEBSOCKET"})

                layer = "ui" if (ext in (".tsx", ".jsx") or rel.startswith(("static/", "web/", "frontend/", "components/", "pages/", "app/"))) else "core"
                modules.append({
                    "path": rel,
                    "name": fn,
                    "stem": os.path.splitext(fn)[0],
                    "layer": layer,
                    "loc": loc,
                    "classes": classes,
                    "funcs": funcs,
                    "status": st,
                    "imports": [],
                    "imported_by": [],
                })

    # Resolve internal module-to-module import edges
    stem_to_mod = {m["stem"]: m for m in modules}
    dep_edges: List[dict] = []
    seen_edges = set()
    for mod in modules:
        txt = file_texts.get(mod["path"], "")
        for m in imp_re.finditer(txt):
            raw_t = m.group(1) or m.group(2) or m.group(3) or m.group(4) or ""
            stem = os.path.splitext(os.path.basename(raw_t.strip().replace(".", "/")))[0]
            dst = stem_to_mod.get(stem)
            if dst and dst["path"] != mod["path"]:
                ek = (mod["path"], dst["path"])
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    mod["imports"].append(dst["path"])
                    dst["imported_by"].append(mod["path"])
                    dep_edges.append({"from": mod["path"], "to": dst["path"]})

    # Sort modules by architectural centrality (connections + LOC)
    modules.sort(key=lambda m: (-(len(m["imports"]) + len(m["imported_by"])), -len(m["classes"]), -m["loc"]))

    # Deduplicate routes cleanly
    uniq_routes = []
    seen_r = set()
    for r in routes:
        rk = (r["method"], r["route"])
        if rk not in seen_r:
            seen_r.add(rk)
            uniq_routes.append(r)

    ui_mods = [m for m in modules if m["layer"] == "ui"][:8]
    core_mods = [m for m in modules if m["layer"] != "ui"][:10]
    runtime_svcs = [
        {"name": f":{sv['port']} {sv['proc']}", "kind": sv.get("tag", "Web"), "url": sv.get("url", ""), "live": True}
        for sv in localhost_servers[:6]
    ] + [
        {"name": sv["name"], "kind": f"MCP · {sv['harness']}", "tools": sv.get("tool_count", 0), "live": bool(sv.get("enabled"))}
        for sv in mcp_servers[:8]
    ]

    return {
        "repo": os.path.basename(root) or root,
        "summary": {
            "modules": len(modules),
            "routes": len(uniq_routes),
            "edges": len(dep_edges),
            "entrypoints": len(entrypoints),
            "services": len(runtime_svcs),
        },
        "entrypoints": entrypoints[:10],
        "ui_modules": ui_mods,
        "core_modules": core_mods,
        "routes": uniq_routes[:60],
        "data_assets": data_assets[:12],
        "services": runtime_svcs,
        "dep_edges": dep_edges[:40],
    }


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


# ── AI TOKEN USAGE TELEMETRY (ANTIGRAVITY + OPENCODE) ────────────────────────
def _strip_trailing_commas(text: str) -> str:
    """Remove trailing commas outside JSON strings without touching values."""
    out = []
    i, n = 0, len(text)
    in_str = False
    esc = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1  # drop the comma, keep the closing token
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_jsonc(raw: str) -> str:
    """Remove // and /* */ comments outside JSON strings + trailing commas."""
    out = []
    i, n = 0, len(raw)
    in_str = False
    esc = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return _strip_trailing_commas("".join(out))


def _load_json_safe(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore").strip()
        if not raw:
            return {}
        data = json.loads(_strip_jsonc(raw))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_json_strict(path: Path) -> dict:
    """Load an editable config for writing. Invalid JSON is an error, never {}."""
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8", errors="ignore").strip()
    if not raw:
        return {}
    try:
        data = json.loads(_strip_jsonc(raw))
    except Exception as e:
        raise ValueError(f"Could not parse {path.name}: {e}")
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def _save_json_atomic(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o600
    tmp = path.with_suffix(path.suffix + ".mc.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, mode)
    if path.is_file():
        backup = path.with_suffix(path.suffix + ".mc.bak")
        try:
            shutil.copy2(path, backup)
        except OSError:
            pass
    os.replace(tmp, path)


def _pretty_model(model: str) -> str:
    if not model:
        return "—"
    m = model.strip()
    if "/" in m:
        m = m.split("/", 1)[-1]
    return m


class TokenTracker:
    def __init__(self):
        self._agy_cache: Dict[str, Tuple[float, int, dict]] = {}
        self._oc_file_cache: Dict[str, Tuple[float, int, dict]] = {}
        self._oc_db_cache: Dict[str, Tuple[tuple, dict]] = {}

    def _parse_agy_transcript(self, path: Path) -> dict:
        key = str(path)
        try:
            st = path.stat()
            mtime, size = st.st_mtime, st.st_size
        except OSError:
            return {}
        cached = self._agy_cache.get(key)
        if cached and cached[0] == mtime and cached[1] == size:
            return cached[2]

        inp = cache_read = out = 0
        turns = 0
        tool_calls = 0
        mcp_calls = 0
        model = ""
        latest_ctx = 0
        turn_history: List[dict] = []
        first_prompt = ""
        header_sample = ""

        try:
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                for line_no, line in enumerate(f):
                    if line_no < 12 and len(header_sample) < 16_000:
                        header_sample += line[:2000]
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not first_prompt and (obj.get("type") == "USER_INPUT" or str(obj.get("source", "")).upper().startswith("USER")) and obj.get("content"):
                        txt = str(obj.get("content", ""))
                        m_req = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", txt, re.S)
                        if m_req:
                            txt = m_req.group(1)
                        txt = re.sub(r"\s+", " ", txt).strip()
                        if txt:
                            first_prompt = txt[:72]
                    if "input_tokens" in obj or "output_tokens" in obj:
                        t_in = int(obj.get("input_tokens") or 0)
                        t_cr = int(obj.get("cache_read_tokens") or 0)
                        t_out = int(obj.get("output_tokens") or 0)
                        inp += t_in
                        cache_read += t_cr
                        out += t_out
                        turns += 1
                        latest_ctx = t_in + t_cr
                        if obj.get("model"):
                            model = str(obj["model"])
                        turn_history.append({
                            "step": int(obj.get("step_index") or turns),
                            "ctx": latest_ctx,
                            "inp": t_in,
                            "cache": t_cr,
                            "out": t_out,
                            "total": t_in + t_cr + t_out,
                        })
                    tcs = obj.get("tool_calls")
                    if isinstance(tcs, list):
                        tool_calls += len(tcs)
                        for tc in tcs:
                            if isinstance(tc, dict):
                                tname = str(tc.get("name") or tc.get("tool") or "")
                                if "mcp" in tname.lower():
                                    mcp_calls += 1
        except OSError:
            return {}

        conv_id = path.parent.parent.parent.name
        rec = {
            "id": conv_id,
            "source": "agy",
            "title": first_prompt or conv_id[:8],
            "model": _pretty_model(model),
            "raw_model": model,
            "input": inp,
            "cache_read": cache_read,
            "output": out,
            "total": inp + cache_read + out,
            "latest_ctx": latest_ctx,
            "turns": turns,
            "tool_calls": tool_calls,
            "mcp_calls": mcp_calls,
            "mtime": mtime,
            "turn_history": turn_history[-16:],
            "_sample": header_sample,
        }
        self._agy_cache[key] = (mtime, size, rec)
        if len(self._agy_cache) > 36:
            oldest = sorted(self._agy_cache.items(), key=lambda kv: kv[1][0])[: len(self._agy_cache) - 30]
            for old_k, _ in oldest:
                self._agy_cache.pop(old_k, None)
        return rec

    def _scan_agy(self, project_path: str) -> dict:
        home = Path.home()
        roots = [
            home / ".gemini" / "antigravity-cli" / "brain",
            home / ".gemini" / "antigravity" / "brain",
        ]
        candidates: List[Tuple[float, Path]] = []
        for r in roots:
            if not r.is_dir():
                continue
            try:
                for conv_dir in r.iterdir():
                    if not conv_dir.is_dir():
                        continue
                    tp = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
                    if tp.is_file():
                        try:
                            candidates.append((tp.stat().st_mtime, tp))
                        except OSError:
                            pass
            except OSError:
                pass

        candidates.sort(key=lambda x: x[0], reverse=True)
        now = time.time()
        convs: List[dict] = []
        tot_in = tot_cr = tot_out = tot_turns = tot_mcp = 0
        day_total = 0
        proj_norm = os.path.abspath(project_path) if project_path else ""
        proj_name = os.path.basename(proj_norm) if proj_norm else ""

        for _, tp in candidates[:30]:
            rec = self._parse_agy_transcript(tp)
            if not rec or rec["turns"] == 0:
                continue
            sample = rec.get("_sample", "")
            matched = bool(proj_norm and (proj_norm in sample or (proj_name and f"/{proj_name}" in sample)))
            tot_in += rec["input"]
            tot_cr += rec["cache_read"]
            tot_out += rec["output"]
            tot_turns += rec["turns"]
            tot_mcp += rec["mcp_calls"]
            if now - rec["mtime"] <= 86400:
                day_total += rec["total"]
            clean = {k: v for k, v in rec.items() if not k.startswith("_")}
            clean["workspace_match"] = matched
            clean["est_cost_usd"] = round(self._estimate_cost_usd(
                rec.get("raw_model") or rec.get("model", ""),
                rec["input"], rec["cache_read"], rec["output"],
            ), 4)
            convs.append(clean)

        active = None
        for c in convs:
            if c["workspace_match"] and (now - c["mtime"]) < 86400:
                active = c
                break
        if active is None and convs:
            active = convs[0]

        est_cost_total = round(sum(c.get("est_cost_usd", 0.0) for c in convs), 4)
        denom = max(1, tot_in + tot_cr)
        return {
            "available": len(convs) > 0,
            "input": tot_in,
            "cache_read": tot_cr,
            "output": tot_out,
            "total": tot_in + tot_cr + tot_out,
            "today_total": day_total,
            "est_cost_usd": est_cost_total,
            "cache_hit_pct": round(100.0 * tot_cr / denom, 1) if (tot_in + tot_cr) > 0 else 0.0,
            "turns": tot_turns,
            "mcp_calls": tot_mcp,
            "active_ctx": active["latest_ctx"] if active else 0,
            "active_model": active["model"] if active else "—",
            "active_total": active["total"] if active else 0,
            "active_mtime": active["mtime"] if active else 0,
            "turn_history": active["turn_history"] if active else [],
            "sessions": [
                {k: v for k, v in c.items() if k != "turn_history"}
                for c in convs[:8]
            ],
        }

    @staticmethod
    def _estimate_cost_usd(model: str, inp: int, cache_read: int, out: int) -> float:
        """Estimate USD cost using approximate $/1M rates (input, cache_read, output)."""
        m = (model or "").lower()
        # (input_per_1m, cache_read_per_1m, output_per_1m)
        if "flash-lite" in m or "flash_lite" in m or "haiku" in m:
            r_in, r_cr, r_out = 0.25, 0.025, 1.00
        elif "flash" in m:
            r_in, r_cr, r_out = 0.35, 0.035, 1.50
        elif "opus" in m:
            r_in, r_cr, r_out = 15.0, 1.50, 75.0
        elif "sonnet" in m:
            r_in, r_cr, r_out = 3.0, 0.30, 15.0
        elif "gpt-5" in m or "o3" in m or "o4" in m:
            r_in, r_cr, r_out = 2.50, 0.25, 10.0
        else:
            # Default pro/neon-tier Gemini rate estimate
            r_in, r_cr, r_out = 1.25, 0.31, 10.0
        return (inp * r_in + cache_read * r_cr + out * r_out) / 1_000_000.0

    @staticmethod
    def _to_int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _to_float(value) -> float:
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _opencode_model_name(value) -> str:
        if isinstance(value, str) and value.strip().startswith("{"):
            try:
                value = json.loads(value)
            except Exception:
                pass
        if isinstance(value, dict):
            value = value.get("id") or value.get("modelID") or ""
        return _pretty_model(str(value or ""))

    @classmethod
    def _message_tokens(cls, payload) -> Optional[Tuple[int, int, int, int, int, float]]:
        if not isinstance(payload, dict):
            return None
        toks = payload.get("tokens")
        if not isinstance(toks, dict):
            return None
        t_in = cls._to_int(toks.get("input"))
        t_out = cls._to_int(toks.get("output"))
        t_reas = cls._to_int(toks.get("reasoning"))
        cache = toks.get("cache") if isinstance(toks.get("cache"), dict) else {}
        t_cr = cls._to_int(cache.get("read"))
        t_cw = cls._to_int(cache.get("write"))
        if (t_in + t_out + t_reas + t_cr + t_cw) == 0:
            return None
        return t_in, t_out, t_reas, t_cr, t_cw, cls._to_float(payload.get("cost"))

    def _scan_opencode_sqlite(self, db_path: Path, project_path: str) -> Optional[dict]:
        if not db_path.is_file():
            return None
        sig = None
        try:
            st = db_path.stat()
            wal = db_path.with_name(db_path.name + "-wal")
            wst = wal.stat() if wal.is_file() else None
            sig = (
                st.st_mtime_ns, st.st_size,
                wst.st_mtime_ns if wst else 0, wst.st_size if wst else 0,
                os.path.abspath(project_path) if project_path else "",
            )
        except OSError:
            pass
        if sig is not None:
            cached = self._oc_db_cache.get(str(db_path))
            if cached and cached[0] == sig:
                return cached[1]
        result = self._scan_opencode_sqlite_uncached(db_path, project_path)
        if sig is not None and result is not None:
            self._oc_db_cache[str(db_path)] = (sig, result)
        return result

    def _scan_opencode_sqlite_uncached(self, db_path: Path, project_path: str) -> Optional[dict]:
        conn = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "session_v2" in tables and "session_message" in tables:
                return self._scan_opencode_v2(conn, tables, project_path)
            if "message" not in tables:
                return None

            sess_meta: Dict[str, dict] = {}
            if "session" in tables:
                scols = {r[1] for r in cur.execute("PRAGMA table_info(session)").fetchall()}
                want = [c for c in ("id", "title", "directory", "time_updated", "time_created") if c in scols]
                if "id" in want:
                    for row in cur.execute(f"SELECT {','.join(want)} FROM session ORDER BY rowid DESC LIMIT 80"):
                        d = dict(row)
                        sess_meta[str(d["id"])] = d

            mcols = {r[1] for r in cur.execute("PRAGMA table_info(message)").fetchall()}
            if "data" not in mcols:
                return None
            sel_cols = [c for c in ("id", "session_id", "time_created", "data") if c in mcols]
            rows = cur.execute(f"SELECT {','.join(sel_cols)} FROM message ORDER BY rowid DESC LIMIT 600").fetchall()
        except Exception:
            return None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

        now = time.time()
        proj_norm = os.path.abspath(project_path) if project_path else ""
        tot_in = tot_out = tot_reas = tot_cr = tot_cw = tot_turns = 0
        tot_cost = 0.0
        day_total = 0
        per_sess: Dict[str, dict] = {}

        for row in reversed(rows):
            d = dict(row)
            try:
                payload = json.loads(d.get("data") or "{}")
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            toks = payload.get("tokens")
            if not isinstance(toks, dict):
                continue
            t_in = int(toks.get("input") or 0)
            t_out = int(toks.get("output") or 0)
            t_reas = int(toks.get("reasoning") or 0)
            cache = toks.get("cache") if isinstance(toks.get("cache"), dict) else {}
            t_cr = int(cache.get("read") or 0)
            t_cw = int(cache.get("write") or 0)
            if (t_in + t_out + t_reas + t_cr + t_cw) == 0:
                continue

            cost = float(payload.get("cost") or 0.0)
            model = _pretty_model(str(payload.get("modelID") or payload.get("model") or ""))
            sid = str(d.get("session_id") or "default")
            ts_raw = d.get("time_created") or (payload.get("time") or {}).get("created") or 0
            ts = float(ts_raw) / 1000.0 if float(ts_raw or 0) > 1e11 else float(ts_raw or 0)

            tot_in += t_in
            tot_out += t_out
            tot_reas += t_reas
            tot_cr += t_cr
            tot_cw += t_cw
            tot_cost += cost
            tot_turns += 1
            step_tot = t_in + t_out + t_reas + t_cr + t_cw
            if ts and (now - ts) <= 86400:
                day_total += step_tot

            sm = sess_meta.get(sid, {})
            sdir = str(sm.get("directory") or "")
            rec = per_sess.setdefault(sid, {
                "id": sid,
                "source": "opencode",
                "title": str(sm.get("title") or sid[:8])[:72],
                "model": model,
                "input": 0, "cache_read": 0, "output": 0, "reasoning": 0, "total": 0,
                "cost_usd": 0.0, "latest_ctx": 0, "turns": 0, "mtime": ts,
                "workspace_match": bool(proj_norm and sdir and os.path.abspath(sdir) == proj_norm),
                "turn_history": [],
            })
            rec["input"] += t_in
            rec["cache_read"] += t_cr
            rec["output"] += t_out + t_reas
            rec["reasoning"] += t_reas
            rec["total"] += step_tot
            rec["cost_usd"] = round(rec["cost_usd"] + cost, 5)
            rec["latest_ctx"] = t_in + t_cr + t_cw
            rec["turns"] += 1
            if model and model != "—":
                rec["model"] = model
            if ts > rec["mtime"]:
                rec["mtime"] = ts
            rec["turn_history"].append({
                "step": rec["turns"],
                "ctx": rec["latest_ctx"],
                "inp": t_in, "cache": t_cr, "out": t_out + t_reas, "total": step_tot,
            })

        sessions = sorted(per_sess.values(), key=lambda x: x["mtime"], reverse=True)
        active = next((s for s in sessions if s["workspace_match"] and (now - s["mtime"]) < 86400), None)
        if active is None and sessions:
            active = sessions[0]
        denom = max(1, tot_in + tot_cr)
        return {
            "available": tot_turns > 0,
            "input": tot_in,
            "cache_read": tot_cr,
            "cache_write": tot_cw,
            "output": tot_out + tot_reas,
            "reasoning": tot_reas,
            "total": tot_in + tot_cr + tot_cw + tot_out + tot_reas,
            "today_total": day_total,
            "cost_usd": round(tot_cost, 4),
            "cache_hit_pct": round(100.0 * tot_cr / denom, 1) if (tot_in + tot_cr) > 0 else 0.0,
            "turns": tot_turns,
            "active_ctx": active["latest_ctx"] if active else 0,
            "active_model": active["model"] if active else "—",
            "active_total": active["total"] if active else 0,
            "active_mtime": active["mtime"] if active else 0,
            "turn_history": active["turn_history"][-16:] if active else [],
            "sessions": [
                {k: v for k, v in s.items() if k != "turn_history"}
                for s in sessions[:6]
            ],
        }

    def _scan_opencode_v2(self, conn: sqlite3.Connection, tables: Set[str], project_path: str) -> dict:
        """Read token telemetry from OpenCode v2 (session_v2 + session_message)."""
        cur = conn.cursor()
        now = time.time()
        proj_norm = os.path.abspath(project_path) if project_path else ""
        scols = {r[1] for r in cur.execute("PRAGMA table_info(session_v2)").fetchall()}
        want = [c for c in (
            "id", "title", "directory", "model", "cost",
            "tokens_input", "tokens_output", "tokens_reasoning",
            "tokens_cache_read", "tokens_cache_write",
            "time_created", "time_updated",
        ) if c in scols]
        mcols: Set[str] = set()
        if "session_message" in tables:
            mcols = {r[1] for r in cur.execute("PRAGMA table_info(session_message)").fetchall()}

        token_sum_sql = (
            "COALESCE(json_extract(data,'$.tokens.input'),0)+"
            "COALESCE(json_extract(data,'$.tokens.output'),0)+"
            "COALESCE(json_extract(data,'$.tokens.reasoning'),0)+"
            "COALESCE(json_extract(data,'$.tokens.cache.read'),0)+"
            "COALESCE(json_extract(data,'$.tokens.cache.write'),0)"
        )
        token_filter = f"CASE WHEN json_valid(data) THEN {token_sum_sql} ELSE 0 END > 0"
        json_ok = True

        def token_rows(where: str, params: tuple, limit: int = 0):
            nonlocal json_ok
            order_col = "time_created" if "time_created" in mcols else "rowid"
            tail = f" ORDER BY {order_col} DESC LIMIT {int(limit)}" if limit else ""
            if json_ok:
                try:
                    return cur.execute(
                        f"SELECT data FROM session_message WHERE {where} AND {token_filter}{tail}",
                        params,
                    ).fetchall()
                except sqlite3.Error:
                    json_ok = False
            return cur.execute(
                f"SELECT data FROM session_message WHERE {where} "
                f"AND data LIKE '%\"tokens\":%'{tail}",
                params,
            ).fetchall()

        turn_counts: Dict[str, int] = {}
        if "session_message" in tables and "data" in mcols:
            try:
                for r in cur.execute(
                    "SELECT session_id, COUNT(*) FROM session_message "
                    f"WHERE {token_filter} GROUP BY session_id"
                ):
                    turn_counts[str(r[0])] = self._to_int(r[1])
            except sqlite3.Error:
                json_ok = False
                try:
                    for r in cur.execute(
                        "SELECT session_id, COUNT(*) FROM session_message "
                        "WHERE data LIKE '%\"tokens\":%' GROUP BY session_id"
                    ):
                        turn_counts[str(r[0])] = self._to_int(r[1])
                except sqlite3.Error:
                    pass

        sessions: List[dict] = []
        tot_in = tot_out = tot_reas = tot_cr = tot_cw = 0
        tot_cost = 0.0
        if "id" in scols:
            for row in cur.execute(f"SELECT {','.join(want)} FROM session_v2 ORDER BY rowid DESC LIMIT 200"):
                d = dict(row)
                sid = str(d.get("id") or "")
                if not sid:
                    continue
                t_in = self._to_int(d.get("tokens_input"))
                t_out = self._to_int(d.get("tokens_output"))
                t_reas = self._to_int(d.get("tokens_reasoning"))
                t_cr = self._to_int(d.get("tokens_cache_read"))
                t_cw = self._to_int(d.get("tokens_cache_write"))
                step_tot = t_in + t_out + t_reas + t_cr + t_cw
                turns = turn_counts.get(sid, 0)
                if step_tot == 0 and turns == 0:
                    continue
                ts = self._to_float(d.get("time_updated") or d.get("time_created"))
                ts = ts / 1000.0 if ts > 1e11 else ts
                directory = str(d.get("directory") or "")
                sessions.append({
                    "id": sid,
                    "source": "opencode",
                    "title": str(d.get("title") or sid[:8])[:72],
                    "model": self._opencode_model_name(d.get("model")),
                    "input": t_in, "cache_read": t_cr, "output": t_out + t_reas,
                    "reasoning": t_reas, "total": step_tot,
                    "cost_usd": round(self._to_float(d.get("cost")), 5),
                    "latest_ctx": 0, "turns": turns, "mtime": ts,
                    "workspace_match": bool(proj_norm and directory and os.path.abspath(directory) == proj_norm),
                    "turn_history": [],
                })
                tot_in += t_in
                tot_out += t_out
                tot_reas += t_reas
                tot_cr += t_cr
                tot_cw += t_cw
                tot_cost += self._to_float(d.get("cost"))

        sessions.sort(key=lambda x: x["mtime"], reverse=True)
        active = next((s for s in sessions if s["workspace_match"] and (now - s["mtime"]) < 86400), None)
        if active is None and sessions:
            active = sessions[0]

        day_total = 0
        if "data" in mcols:
            if "time_created" in mcols:
                try:
                    since = int((now - 86400) * 1000)
                    for r in token_rows("time_created >= ?", (since,)):
                        try:
                            usage = self._message_tokens(json.loads(r[0] or "{}"))
                        except Exception:
                            usage = None
                        if usage:
                            day_total += usage[0] + usage[1] + usage[2] + usage[3] + usage[4]
                except sqlite3.Error:
                    pass
            if active:
                try:
                    hist_rows = token_rows("session_id=?", (active["id"],), limit=16)
                except sqlite3.Error:
                    hist_rows = []
                hist: List[dict] = []
                newest_model = ""
                for r in reversed(hist_rows):
                    try:
                        payload = json.loads(r[0] or "{}")
                    except Exception:
                        continue
                    usage = self._message_tokens(payload)
                    if not usage:
                        continue
                    t_in, t_out, t_reas, t_cr, t_cw, _cost = usage
                    ctx = t_in + t_cr + t_cw
                    newest_model = self._opencode_model_name(
                        payload.get("modelID") or payload.get("model")
                    ) or newest_model
                    hist.append({
                        "step": 0, "ctx": ctx,
                        "inp": t_in, "cache": t_cr, "out": t_out + t_reas,
                        "total": t_in + t_out + t_reas + t_cr + t_cw,
                    })
                base = max(0, active["turns"] - len(hist))
                for i, h in enumerate(hist):
                    h["step"] = base + i + 1
                active["turn_history"] = hist
                if hist:
                    active["latest_ctx"] = hist[-1]["ctx"]
                if (not active["model"] or active["model"] == "—") and newest_model:
                    active["model"] = newest_model

        tot_turns = sum(turn_counts.values()) if turn_counts else sum(s["turns"] for s in sessions)
        denom = max(1, tot_in + tot_cr)
        return {
            "available": (tot_in + tot_out + tot_reas + tot_cr + tot_cw) > 0,
            "input": tot_in,
            "cache_read": tot_cr,
            "cache_write": tot_cw,
            "output": tot_out + tot_reas,
            "reasoning": tot_reas,
            "total": tot_in + tot_cr + tot_cw + tot_out + tot_reas,
            "today_total": day_total,
            "cost_usd": round(tot_cost, 4),
            "cache_hit_pct": round(100.0 * tot_cr / denom, 1) if (tot_in + tot_cr) > 0 else 0.0,
            "turns": tot_turns,
            "active_ctx": active["latest_ctx"] if active else 0,
            "active_model": active["model"] if active else "—",
            "active_total": active["total"] if active else 0,
            "active_mtime": active["mtime"] if active else 0,
            "turn_history": active["turn_history"][-16:] if active else [],
            "sessions": [
                {k: v for k, v in s.items() if k != "turn_history"}
                for s in sessions[:6]
            ],
        }

    def _scan_opencode_files(self, msg_root: Path) -> dict:
        if not msg_root.is_dir():
            return {"available": False, "input": 0, "cache_read": 0, "output": 0, "total": 0, "today_total": 0, "cost_usd": 0.0, "cache_hit_pct": 0.0, "turns": 0, "active_ctx": 0, "active_model": "—", "active_total": 0, "active_mtime": 0, "turn_history": [], "sessions": []}
        now = time.time()
        tot_in = tot_cr = tot_out = tot_turns = day_total = 0
        tot_cost = 0.0
        sessions: List[dict] = []
        try:
            sdirs = sorted(
                [p for p in msg_root.iterdir() if p.is_dir()],
                key=lambda p: p.stat().st_mtime, reverse=True
            )[:25]
        except OSError:
            sdirs = []

        for sd in sdirs:
            s_in = s_cr = s_out = s_turns = s_ctx = 0
            s_cost = 0.0
            s_model = "—"
            s_mtime = 0.0
            s_hist = []
            try:
                mfiles = sorted(sd.glob("*.json"), key=lambda p: p.stat().st_mtime)
            except OSError:
                continue
            for mf in mfiles[-80:]:
                try:
                    st = mf.stat()
                    key = str(mf)
                    cached = self._oc_file_cache.get(key)
                    if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
                        payload = cached[2]
                    else:
                        payload = json.loads(mf.read_text(encoding="utf-8", errors="ignore"))
                        self._oc_file_cache[key] = (st.st_mtime, st.st_size, payload)
                        if len(self._oc_file_cache) > 120:
                            oldest = sorted(self._oc_file_cache.items(), key=lambda kv: kv[1][0])[:30]
                            for old_k, _ in oldest:
                                self._oc_file_cache.pop(old_k, None)
                except Exception:
                    continue
                toks = payload.get("tokens") if isinstance(payload, dict) else None
                if not isinstance(toks, dict):
                    continue
                t_in = int(toks.get("input") or 0)
                t_out = int(toks.get("output") or 0) + int(toks.get("reasoning") or 0)
                cache = toks.get("cache") if isinstance(toks.get("cache"), dict) else {}
                t_cr = int(cache.get("read") or 0)
                if (t_in + t_out + t_cr) == 0:
                    continue
                s_in += t_in
                s_cr += t_cr
                s_out += t_out
                s_cost += float(payload.get("cost") or 0.0)
                s_ctx = t_in + t_cr
                s_turns += 1
                if payload.get("modelID"):
                    s_model = _pretty_model(str(payload["modelID"]))
                s_mtime = max(s_mtime, st.st_mtime)
                s_hist.append({"step": s_turns, "ctx": s_ctx, "inp": t_in, "cache": t_cr, "out": t_out, "total": t_in + t_cr + t_out})
            if s_turns > 0:
                s_tot = s_in + s_cr + s_out
                tot_in += s_in; tot_cr += s_cr; tot_out += s_out; tot_turns += s_turns; tot_cost += s_cost
                if now - s_mtime <= 86400:
                    day_total += s_tot
                sessions.append({
                    "id": sd.name, "source": "opencode", "title": sd.name[:12], "model": s_model,
                    "input": s_in, "cache_read": s_cr, "output": s_out, "total": s_tot,
                    "cost_usd": round(s_cost, 4), "latest_ctx": s_ctx, "turns": s_turns,
                    "mtime": s_mtime, "workspace_match": False, "turn_history": s_hist[-16:],
                })

        active = sessions[0] if sessions else None
        denom = max(1, tot_in + tot_cr)
        return {
            "available": tot_turns > 0,
            "input": tot_in, "cache_read": tot_cr, "output": tot_out,
            "total": tot_in + tot_cr + tot_out, "today_total": day_total,
            "cost_usd": round(tot_cost, 4),
            "cache_hit_pct": round(100.0 * tot_cr / denom, 1) if (tot_in + tot_cr) > 0 else 0.0,
            "turns": tot_turns,
            "active_ctx": active["latest_ctx"] if active else 0,
            "active_model": active["model"] if active else "—",
            "active_total": active["total"] if active else 0,
            "active_mtime": active["mtime"] if active else 0,
            "turn_history": active["turn_history"] if active else [],
            "sessions": [{k: v for k, v in s.items() if k != "turn_history"} for s in sessions[:6]],
        }

    def snapshot(self, project_path: str = "") -> dict:
        agy = self._scan_agy(project_path)
        oc_base = Path.home() / ".local" / "share" / "opencode"
        oc = self._scan_opencode_sqlite(oc_base / "opencode.db", project_path)
        if not oc or not oc.get("available"):
            oc = self._scan_opencode_files(oc_base / "storage" / "message")

        # Determine most recently active harness
        active_src = "none"
        primary = None
        if agy["available"] and oc["available"]:
            if agy["active_mtime"] >= oc["active_mtime"]:
                active_src, primary = "agy", agy
            else:
                active_src, primary = "opencode", oc
        elif agy["available"]:
            active_src, primary = "agy", agy
        elif oc["available"]:
            active_src, primary = "opencode", oc

        comb_in = agy["input"] + oc["input"]
        comb_cr = agy["cache_read"] + oc["cache_read"]
        comb_out = agy["output"] + oc["output"]
        comb_tot = agy["total"] + oc["total"]
        comb_today = agy["today_total"] + oc["today_total"]
        denom = max(1, comb_in + comb_cr)

        all_sessions = sorted(
            agy["sessions"] + oc["sessions"],
            key=lambda x: x.get("mtime", 0),
            reverse=True,
        )[:10]

        return {
            "active_source": active_src,
            "active_ctx": primary["active_ctx"] if primary else 0,
            "active_model": primary["active_model"] if primary else "—",
            "active_session_total": primary["active_total"] if primary else 0,
            "total_24h": comb_today,
            "total_all": comb_tot,
            "input": comb_in,
            "cache_read": comb_cr,
            "output": comb_out,
            "cache_hit_pct": round(100.0 * comb_cr / denom, 1) if (comb_in + comb_cr) > 0 else 0.0,
            "cost_usd": round(oc.get("cost_usd", 0.0), 4),
            "est_cost_usd": round(agy.get("est_cost_usd", 0.0), 4),
            "turns": agy["turns"] + oc["turns"],
            "mcp_calls": agy.get("mcp_calls", 0),
            "turn_history": primary["turn_history"] if primary else [],
            "agy": {k: v for k, v in agy.items() if k != "turn_history"},
            "opencode": {k: v for k, v in oc.items() if k != "turn_history"},
            "sessions": all_sessions,
        }


# ── UNIFIED MCP HUB (ANTIGRAVITY + OPENCODE + PROJECT .mcp.json) ─────────────
class McpHub:
    def _config_specs(self, project_path: str) -> List[dict]:
        home = Path.home()
        specs = [
            {
                "id": "agy-global",
                "label": "AGY Global",
                "harness": "agy",
                "schema": "mcpServers",
                "path": home / ".gemini" / "config" / "mcp_config.json",
            },
            {
                "id": "opencode-global",
                "label": "OpenCode Global",
                "harness": "opencode",
                "schema": "opencode",
                "path": home / ".config" / "opencode" / "opencode.json",
            },
        ]
        if project_path:
            pp = Path(project_path)
            specs.extend([
                {
                    "id": "project-mcp",
                    "label": "Project .mcp.json",
                    "harness": "project",
                    "schema": "mcpServers",
                    "path": pp / ".mcp.json",
                },
                {
                    "id": "agy-workspace",
                    "label": "AGY Workspace",
                    "harness": "agy",
                    "schema": "mcpServers",
                    "path": pp / ".agents" / "mcp_config.json",
                },
                {
                    "id": "opencode-workspace",
                    "label": "OpenCode Project",
                    "harness": "opencode",
                    "schema": "opencode",
                    "path": pp / "opencode.json",
                },
            ])
        return specs

    @staticmethod
    def _opencode_container(data: dict, create: bool = False) -> dict:
        """Return OpenCode's mcp.servers map (v2 schema)."""
        mcp = data.get("mcp")
        if not isinstance(mcp, dict):
            if not create:
                return {}
            mcp = {}
            data["mcp"] = mcp
        servers = mcp.get("servers")
        if not isinstance(servers, dict):
            if not create:
                return {}
            servers = {}
            mcp["servers"] = servers
        return servers

    @classmethod
    def _opencode_entries(cls, data: dict) -> Dict[str, dict]:
        """Read both mcp.servers and the deprecated direct mcp.<name> layout."""
        mcp = data.get("mcp")
        if not isinstance(mcp, dict):
            return {}
        entries: Dict[str, dict] = {}
        servers = mcp.get("servers")
        if isinstance(servers, dict):
            entries.update({k: v for k, v in servers.items() if isinstance(v, dict)})
        for key, cfg in mcp.items():
            if key in ("servers", "timeout") or not isinstance(cfg, dict):
                continue
            if cfg.get("command") or cfg.get("url") or cfg.get("type") in ("local", "remote"):
                entries.setdefault(key, cfg)
        return entries

    def _discover_cached_tools(self) -> Dict[str, List[dict]]:
        home = Path.home()
        tools_by_server: Dict[str, List[dict]] = {}
        for base in (
            home / ".gemini" / "antigravity-cli" / "mcp",
            home / ".gemini" / "antigravity" / "mcp",
        ):
            if not base.is_dir():
                continue
            try:
                for sdir in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                    if not sdir.is_dir():
                        continue
                    sname = sdir.name
                    if sname in tools_by_server:
                        continue
                    tlist = []
                    for jf in sorted(sdir.glob("*.json"), key=lambda p: p.name.lower()):
                        td = _load_json_safe(jf)
                        tname = str(td.get("name") or jf.stem)
                        tdesc = str(td.get("description") or "").strip().splitlines()[0][:110] if td.get("description") else ""
                        tlist.append({"name": tname, "description": tdesc})
                    tools_by_server[sname] = tlist
            except OSError:
                pass
        return tools_by_server

    def _normalize_entry(self, name: str, cfg: dict, spec: dict, enabled: bool, tools_map: Dict[str, List[dict]]) -> dict:
        schema = spec["schema"]
        transport = "stdio"
        command = ""
        args: List[str] = []
        url = ""
        env: Dict[str, str] = {}

        if schema == "opencode":
            stype = str(cfg.get("type") or ("remote" if cfg.get("url") else "local")).lower()
            if stype == "remote" or cfg.get("url"):
                transport = "http"
                url = str(cfg.get("url") or "")
            else:
                transport = "stdio"
                cmd_val = cfg.get("command")
                if isinstance(cmd_val, list) and cmd_val:
                    command = str(cmd_val[0])
                    args = [str(x) for x in cmd_val[1:]]
                elif isinstance(cmd_val, str):
                    parts = shlex.split(cmd_val) if cmd_val.strip() else []
                    command = parts[0] if parts else ""
                    args = parts[1:] if len(parts) > 1 else []
            raw_env = cfg.get("environment") or cfg.get("env") or {}
            if isinstance(raw_env, dict):
                env = {str(k): str(v) for k, v in raw_env.items()}
            # v2 mcp.servers uses "disabled"; deprecated flat mcp.<name> used "enabled".
            enabled = cfg.get("disabled") is not True and cfg.get("enabled") is not False
        else:
            if cfg.get("url") or cfg.get("serverUrl"):
                transport = "http"
                url = str(cfg.get("url") or cfg.get("serverUrl") or "")
            else:
                transport = "stdio"
                command = str(cfg.get("command") or "")
                raw_args = cfg.get("args")
                if isinstance(raw_args, list):
                    args = [str(x) for x in raw_args]
            raw_env = cfg.get("env") or {}
            if isinstance(raw_env, dict):
                env = {str(k): str(v) for k, v in raw_env.items()}
            # Antigravity's native disable flag lives inside the server entry.
            if cfg.get("disabled") is True or cfg.get("enabled") is False:
                enabled = False

        bin_ok = None
        if transport == "stdio" and command:
            bin_ok = bool(shutil.which(command) or os.path.isfile(os.path.expanduser(command)))

        tools = tools_map.get(name, [])
        preview = url if transport == "http" else " ".join([command] + args).strip()
        return {
            "name": name,
            "source_id": spec["id"],
            "source_label": spec["label"],
            "harness": spec["harness"],
            "config_path": str(spec["path"]).replace(str(Path.home()), "~"),
            "transport": transport,
            "command": command,
            "args": args,
            "url": url,
            "env_keys": sorted(env.keys()),
            "preview": preview,
            "enabled": enabled,
            "bin_ok": bin_ok,
            "readonly": False,
            "tool_count": len(tools),
            "tools": tools,
        }

    def list_all(self, project_path: str) -> dict:
        specs = self._config_specs(project_path)
        tools_map = self._discover_cached_tools()
        servers: List[dict] = []
        seen_names_by_harness: Dict[str, Set[str]] = {"agy": set(), "opencode": set(), "project": set()}

        for spec in specs:
            data = _load_json_safe(spec["path"])
            if not data:
                continue
            if spec["schema"] == "opencode":
                for name, cfg in self._opencode_entries(data).items():
                    rec = self._normalize_entry(name, cfg, spec, True, tools_map)
                    servers.append(rec)
                    seen_names_by_harness["opencode"].add(name)
            else:
                for key, is_en in (("mcpServers", True), ("_disabledMcpServers", False)):
                    obj = data.get(key)
                    if isinstance(obj, dict):
                        for name, cfg in obj.items():
                            if not isinstance(cfg, dict):
                                continue
                            rec = self._normalize_entry(name, cfg, spec, is_en, tools_map)
                            servers.append(rec)
                            seen_names_by_harness[spec["harness"]].add(name)

        # Surface runtime-discovered AGY MCP servers not present in local editable files
        for sname, tlist in sorted(tools_map.items()):
            if sname not in seen_names_by_harness["agy"]:
                servers.append({
                    "name": sname,
                    "source_id": "agy-runtime",
                    "source_label": "AGY Runtime",
                    "harness": "agy",
                    "config_path": "~/.gemini/antigravity-cli/mcp/" + sname,
                    "transport": "discovered",
                    "command": "",
                    "args": [],
                    "url": "",
                    "env_keys": [],
                    "preview": f"Discovered by Antigravity ({len(tlist)} cached tool schemas)",
                    "enabled": True,
                    "bin_ok": True,
                    "readonly": True,
                    "tool_count": len(tlist),
                    "tools": tlist,
                })
                seen_names_by_harness["agy"].add(sname)

        # Annotate sync opportunities between agy and opencode
        for sv in servers:
            if sv["readonly"]:
                sv["can_sync_to"] = None
            elif sv["harness"] == "agy" and sv["name"] not in seen_names_by_harness["opencode"]:
                sv["can_sync_to"] = "opencode-global"
            elif sv["harness"] == "opencode" and sv["name"] not in seen_names_by_harness["agy"]:
                sv["can_sync_to"] = "agy-global"
            elif sv["harness"] == "project":
                if sv["name"] not in seen_names_by_harness["agy"]:
                    sv["can_sync_to"] = "agy-global"
                elif sv["name"] not in seen_names_by_harness["opencode"]:
                    sv["can_sync_to"] = "opencode-global"
                else:
                    sv["can_sync_to"] = None
            else:
                sv["can_sync_to"] = None

        enabled_cnt = sum(1 for s in servers if s["enabled"])
        unique_tools = sum(len(v) for v in tools_map.values())
        return {
            "servers": servers,
            "summary": {
                "total": len(servers),
                "enabled": enabled_cnt,
                "tools_total": unique_tools,
                "agy_count": len(seen_names_by_harness["agy"]),
                "opencode_count": len(seen_names_by_harness["opencode"]),
                "project_count": len(seen_names_by_harness["project"]),
            },
        }

    def _find_spec(self, project_path: str, source_id: str) -> Optional[dict]:
        for sp in self._config_specs(project_path):
            if sp["id"] == source_id:
                return sp
        return None

    def _build_entry_for_schema(self, schema: str, transport: str, command: str, args: List[str], url: str, env: Dict[str, str], native_disable: bool = False) -> dict:
        if schema == "opencode":
            if transport == "http":
                entry: dict = {"type": "remote", "url": url}
            else:
                entry = {"type": "local", "command": [command] + args}
            if env:
                entry["environment"] = env
            return entry
        if not native_disable:
            # Generic .mcp.json / project configs keep the portable shape.
            if transport == "http":
                return {"url": url}
            entry = {"command": command, "args": args}
            if env:
                entry["env"] = env
            return entry
        # Antigravity understands its native disabled flag and serverUrl key.
        if transport == "http":
            return {"serverUrl": url, "disabled": False}
        entry = {"type": "stdio", "command": command, "args": args, "disabled": False}
        if env:
            entry["env"] = env
        return entry

    def add_server(self, project_path: str, name: str, target: str, transport: str, command: str, args: List[str], url: str, env: Dict[str, str]) -> List[str]:
        clean_name = re.sub(r"[^a-zA-Z0-9._-]", "-", name.strip())
        if not clean_name:
            raise ValueError("Server name is required")
        if transport == "http" and not url.strip():
            raise ValueError("HTTP URL is required")
        if transport == "stdio" and not command.strip():
            raise ValueError("Command is required")

        target_ids = ["agy-global", "opencode-global"] if target == "both" else [target]
        # Parse every target before writing so a bad second config can't leave
        # the first target half-updated.
        prepared = []
        for tid in target_ids:
            spec = self._find_spec(project_path, tid)
            if not spec:
                raise ValueError(f"Unknown target: {tid}")
            prepared.append((spec, _load_json_strict(spec["path"])))

        written = []
        for spec, data in prepared:
            entry = self._build_entry_for_schema(
                spec["schema"], transport, command.strip(), args, url.strip(), env,
                native_disable=(spec["harness"] == "agy"),
            )
            if spec["schema"] == "opencode":
                servers = self._opencode_container(data, create=True)
                servers[clean_name] = entry
                # Drop an old deprecated direct entry with the same name.
                mcp = data.get("mcp")
                if isinstance(mcp, dict) and clean_name in mcp:
                    mcp.pop(clean_name, None)
            else:
                if not isinstance(data.get("mcpServers"), dict):
                    data["mcpServers"] = {}
                data["mcpServers"][clean_name] = entry
                if isinstance(data.get("_disabledMcpServers"), dict):
                    data["_disabledMcpServers"].pop(clean_name, None)
            _save_json_atomic(spec["path"], data)
            written.append(spec["label"])
        return written

    def toggle_server(self, project_path: str, name: str, source_id: str) -> bool:
        spec = self._find_spec(project_path, source_id)
        if not spec:
            raise ValueError("Cannot modify this source")
        data = _load_json_strict(spec["path"])
        if spec["schema"] == "opencode":
            servers = self._opencode_container(data)
            if name in servers:
                entry = servers[name]
                if not isinstance(entry, dict):
                    raise ValueError("Server entry is invalid")
                # v2 mcp.servers entries use the native "disabled" flag.
                # Treat a legacy "enabled": false written by older MC as disabled.
                was_disabled = entry.get("disabled") is True or entry.get("enabled") is False
                entry.pop("enabled", None)
                entry["disabled"] = not was_disabled
                _save_json_atomic(spec["path"], data)
                return was_disabled
            mcp = data.get("mcp")
            entry = mcp.get(name) if isinstance(mcp, dict) else None
            if not isinstance(entry, dict):
                raise ValueError("Server not found")
            # Deprecated flat mcp.<name> entries use "enabled".
            cur = entry.get("enabled", True) is not False
            entry["enabled"] = not cur
            _save_json_atomic(spec["path"], data)
            return not cur
        else:
            active = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else {}
            disabled = data.get("_disabledMcpServers") if isinstance(data.get("_disabledMcpServers"), dict) else {}
            native = spec["harness"] == "agy"
            if name in active:
                entry = active[name]
                if not isinstance(entry, dict):
                    raise ValueError("Server entry is invalid")
                if native:
                    # AGY supports a native per-server disabled flag.
                    enabled = entry.get("disabled") is not True and entry.get("enabled") is not False
                    if enabled:
                        entry["disabled"] = True
                        entry.pop("enabled", None)
                    else:
                        entry["disabled"] = False
                        entry.pop("enabled", None)
                    _save_json_atomic(spec["path"], data)
                    return not enabled
                # Generic project configs: move between active/disabled maps.
                disabled[name] = active.pop(name)
                data["mcpServers"] = active
                data["_disabledMcpServers"] = disabled
                _save_json_atomic(spec["path"], data)
                return False
            elif name in disabled:
                entry = disabled.pop(name)
                if isinstance(entry, dict):
                    entry.pop("disabled", None)
                active[name] = entry
                data["mcpServers"] = active
                if disabled:
                    data["_disabledMcpServers"] = disabled
                else:
                    data.pop("_disabledMcpServers", None)
                _save_json_atomic(spec["path"], data)
                return True
            raise ValueError("Server not found")

    def delete_server(self, project_path: str, name: str, source_id: str):
        spec = self._find_spec(project_path, source_id)
        if not spec:
            raise ValueError("Cannot modify this source")
        data = _load_json_strict(spec["path"])
        removed = False
        if spec["schema"] == "opencode":
            servers = self._opencode_container(data)
            if name in servers:
                del servers[name]
                removed = True
            mcp = data.get("mcp")
            if isinstance(mcp, dict) and name in mcp:
                del mcp[name]
                removed = True
        else:
            for k in ("mcpServers", "_disabledMcpServers"):
                if isinstance(data.get(k), dict) and name in data[k]:
                    del data[k][name]
                    removed = True
            if isinstance(data.get("_disabledMcpServers"), dict) and not data["_disabledMcpServers"]:
                data.pop("_disabledMcpServers", None)
        if not removed:
            raise ValueError("Server not found")
        _save_json_atomic(spec["path"], data)

    def sync_server(self, project_path: str, name: str, from_source: str, to_target: str) -> str:
        all_info = self.list_all(project_path)
        src = next((s for s in all_info["servers"] if s["name"] == name and s["source_id"] == from_source), None)
        if not src or src["readonly"]:
            raise ValueError("Source server not syncable")
        # Re-read raw env from source file so secrets aren't dropped
        src_spec = self._find_spec(project_path, from_source)
        env: Dict[str, str] = {}
        if src_spec:
            raw = _load_json_strict(src_spec["path"])
            if src_spec["schema"] == "opencode":
                entry = self._opencode_entries(raw).get(name, {})
                env = entry.get("environment") or entry.get("env") or {}
            else:
                entry = (raw.get("mcpServers") or {}).get(name) or (raw.get("_disabledMcpServers") or {}).get(name) or {}
                env = entry.get("env") or {}
        written = self.add_server(
            project_path, name, to_target, src["transport"],
            src["command"], src["args"], src["url"],
            env if isinstance(env, dict) else {},
        )
        # Preserve the source's enabled/disabled state on the target.
        if not src["enabled"]:
            self.toggle_server(project_path, name, to_target)
        return written[0]

    def test_server(self, project_path: str, name: str, source_id: str) -> dict:
        all_info = self.list_all(project_path)
        sv = next((s for s in all_info["servers"] if s["name"] == name and s["source_id"] == source_id), None)
        if not sv:
            return {"ok": False, "detail": "Server not found"}
        if sv["transport"] == "discovered":
            return {"ok": True, "detail": f"Active runtime cache ({sv['tool_count']} tools)"}
        if sv["transport"] == "stdio":
            cmd = sv["command"]
            resolved = shutil.which(cmd) or (os.path.expanduser(cmd) if os.path.isfile(os.path.expanduser(cmd)) else None)
            if resolved:
                return {"ok": True, "detail": f"Executable found: {resolved}"}
            return {"ok": False, "detail": f"Executable not found in PATH: {cmd}"}
        if sv["transport"] == "http":
            parsed = urllib.parse.urlparse(sv["url"])
            host = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if not host:
                return {"ok": False, "detail": "Invalid URL"}
            try:
                t0 = time.time()
                with socket.create_connection((host, port), timeout=2.0):
                    ms = int((time.time() - t0) * 1000)
                return {"ok": True, "detail": f"TCP {host}:{port} reachable ({ms}ms)"}
            except Exception as e:
                return {"ok": False, "detail": f"Unreachable ({host}:{port}): {e}"}
        return {"ok": False, "detail": "Unknown transport"}


# ── HTTP / WS APPLICATION ────────────────────────────────────────────────────
def _origin_is_local(origin: str, port: int) -> bool:
    try:
        parsed = urllib.parse.urlparse(origin)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        return False
    origin_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return origin_port == port


def _json_error(message: str) -> web.Response:
    return web.json_response({"error": message}, status=400)


async def read_json_object(request: web.Request) -> Tuple[Optional[dict], Optional[web.Response]]:
    """Parse a JSON object body. Invalid JSON or non-objects become HTTP 400."""
    try:
        data = await request.json()
    except Exception:
        return None, _json_error("invalid JSON body")
    if not isinstance(data, dict):
        return None, _json_error("JSON body must be an object")
    return data, None


def json_str(
    body: dict, key: str, default: str = "", *, required: bool = False
) -> Tuple[Optional[str], Optional[web.Response]]:
    if key not in body or body[key] is None:
        if required:
            return None, _json_error(f"{key} is required")
        return default, None
    val = body[key]
    if not isinstance(val, str):
        return None, _json_error(f"{key} must be a string")
    return val, None


def json_bool(body: dict, key: str) -> Tuple[Optional[bool], Optional[web.Response]]:
    if key not in body:
        return None, None
    val = body[key]
    if not isinstance(val, bool):
        return None, _json_error(f"{key} must be a boolean")
    return val, None


def json_number(
    body: dict, key: str, default: float
) -> Tuple[Optional[float], Optional[web.Response]]:
    if key not in body or body[key] is None:
        return default, None
    val = body[key]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None, _json_error(f"{key} must be a number")
    return float(val), None


def json_int(
    body: dict, key: str, default: int
) -> Tuple[Optional[int], Optional[web.Response]]:
    if key not in body or body[key] is None:
        return default, None
    val = body[key]
    if isinstance(val, bool) or not isinstance(val, int):
        return None, _json_error(f"{key} must be an integer")
    return val, None


PERSYST_CONTEXT_CHAR_BUDGET = 2800
_PERSYST_RULE_RELPATHS = (
    Path(".agents") / "AGENTS.md",
    Path(".cursor") / "rules" / "scopekeep.mdc",
    Path(".github") / "copilot-instructions.md",
    Path(".cursorrules"),
    Path(".scopekeeprules.md"),
)


def _memory_items(payload) -> list:
    if not isinstance(payload, dict):
        return []
    items = payload.get("memories") or payload.get("results") or []
    return items if isinstance(items, list) else []


def format_persyst_active_context(
    memories: list, budget: int = PERSYST_CONTEXT_CHAR_BUDGET
) -> str:
    """Render active memories into a compact AGENTS.md context block."""
    lines: List[str] = []
    used = 0
    seen = set()
    for item in memories:
        if isinstance(item, dict):
            content = str(item.get("content") or "").strip()
        else:
            content = str(item or "").strip()
        if not content:
            continue
        key = content.lower()
        if key in seen:
            continue
        seen.add(key)
        flat = " ".join(content.split())
        avail = budget - used - (1 if lines else 0)
        if avail < 8:
            break
        line = f"- {flat}"
        if len(line) > avail:
            cut = max(0, avail - 1)
            if cut < 12:
                break
            line = line[:cut].rstrip() + "…"
            lines.append(line)
            break
        lines.append(line)
        used += len(line) + (1 if len(lines) > 1 else 0)
    if not lines:
        return "*No active memories loaded for this project.*"
    return "\n".join(lines)


def write_persyst_rules_context(proj: str, context_md: str) -> int:
    """Replace the Active Context block in existing workspace rule files."""
    pp = Path(proj)
    start = "<!-- PERSYST_CONTEXT_START -->"
    end = "<!-- PERSYST_CONTEXT_END -->"
    block = f"{start}\n{context_md.strip()}\n{end}"
    updated = 0
    for rel in _PERSYST_RULE_RELPATHS:
        fp = pp / rel
        if not fp.is_file():
            continue
        try:
            raw = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        sidx = raw.find(start)
        eidx = raw.find(end)
        if sidx == -1 or eidx == -1 or eidx < sidx:
            continue
        new = raw[:sidx] + block + raw[eidx + len(end) :]
        if new == raw:
            continue
        try:
            fp.write_text(new, encoding="utf-8")
            updated += 1
        except OSError:
            pass
    return updated


def _request_is_local(request: web.Request) -> bool:
    """Reject DNS-rebinding and cross-site requests before they reach handlers."""
    port = request.url.port or 80
    host = (request.headers.get("Host") or "").strip().lower()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        allowed_hosts.update({"127.0.0.1", "localhost"})
    if host not in allowed_hosts:
        return False
    origin = request.headers.get("Origin")
    if origin and not _origin_is_local(origin, port):
        return False
    return True


def create_app(mc: MissionControlServer) -> web.Application:
    def _token_matches(request: web.Request) -> bool:
        expected = mc.auth_token
        if not expected:
            return True
        cand = (
            request.headers.get("X-MC-Token")
            or request.query.get("token")
            or request.cookies.get("mc_token")
            or ""
        )
        return bool(cand) and secrets.compare_digest(cand, expected)

    @web.middleware
    async def local_guard(request: web.Request, handler):
        if not _request_is_local(request):
            return web.json_response({"error": "forbidden"}, status=403)
        if not request.path.startswith("/static/") and request.path != "/favicon.svg":
            if not _token_matches(request):
                if request.path == "/":
                    return web.Response(
                        status=401,
                        text="Mission Control: missing or invalid launch token. Open the URL printed by `mc` / `mc --web`.\n",
                    )
                return web.json_response({"error": "unauthorized"}, status=401)
        if request.method in ("POST", "PUT", "PATCH"):
            ctype = request.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return web.json_response(
                    {"error": "content-type must be application/json"}, status=415
                )
        return await handler(request)

    app = web.Application(middlewares=[local_guard])

    def session_not_found():
        return web.json_response({"error": "session not found"}, status=404)

    def request_session(req: web.Request) -> Optional[ProjectSession]:
        return mc.get_session(req.query.get("session"))

    async def favicon(_req):
        return web.FileResponse(APP_DIR / "assets" / "mission-control.svg")

    async def index(_req):
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        meta = f'<meta name="mc-token" content="{mc.auth_token}" />'
        if "</head>" in html:
            html = html.replace("</head>", f"  {meta}\n</head>", 1)
        resp = web.Response(text=html, content_type="text/html")
        resp.set_cookie("mc_token", mc.auth_token, path="/", samesite="Strict", httponly=False)
        return resp

    async def api_telemetry(_req):
        snap = await asyncio.to_thread(mc.telemetry.snapshot)
        active_ptys = sum(1 for s in mc.sessions.values() for p in s.ptys.values() if p.started and not p.exited)
        snap["active_ptys"] = active_ptys
        snap["notifications_enabled"] = mc.store.notifications_enabled()
        snap["last_notification"] = mc.last_notification
        return web.json_response(snap)

    async def api_sessions(_req):
        def payload():
            return [mc.sessions[sid].to_dict() for sid in list(mc.order) if sid in mc.sessions]

        sessions = await asyncio.to_thread(payload)
        return web.json_response({"sessions": sessions})

    async def api_add_session(req):
        data, err = await read_json_object(req)
        if err is not None:
            return err
        path, err = json_str(data, "path", required=True)
        if err is not None:
            return err
        path = path.strip()
        if not path:
            return web.json_response({"error": "missing path"}, status=400)
        expanded = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(expanded):
            return web.json_response({"error": f"Not a directory: {expanded}"}, status=400)
        s = mc.add_session(expanded)
        return web.json_response({"session": await asyncio.to_thread(s.to_dict)})

    async def api_delete_session(req):
        sid = req.match_info["sid"]
        if sid not in mc.sessions:
            return session_not_found()
        await asyncio.to_thread(mc.remove_session, sid)
        return web.json_response({"ok": True})

    async def api_browse_dirs(_req):
        def list_dirs():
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
            return dirs

        return web.json_response({"dirs": await asyncio.to_thread(list_dirs)})

    async def api_tree(req):
        s = request_session(req)
        if not s:
            return session_not_found()

        def payload():
            g = s.git_summary()
            tree, truncated = build_tree(s.path, g["statuses"])
            return {
                "root": s.name, "path": s.path, "branch": g["branch"],
                "changed": g["changed"], "ins": g["ins"], "dels": g["dels"],
                "statuses": g["statuses"],
                "tree": tree, "truncated": truncated, "max_entries": 400,
            }

        return web.json_response(await asyncio.to_thread(payload))

    async def api_search(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        q = req.query.get("q", "").strip()
        if len(q) < 2:
            return web.json_response({"matches": []})
        cmd = [
            "rg", "--no-heading", "--line-number", "--smart-case", "--max-count", "8",
            "--max-columns", "160", "--fixed-strings", "--", q, "."
        ]
        rc, out, _ = await asyncio.to_thread(run_cmd, cmd, s.path, 2.5)
        matches = []
        if rc in (0, 1):
            for line in out.splitlines()[:80]:
                parts = line.split(":", 2)
                if len(parts) == 3:
                    rel = parts[0].lstrip("./")
                    matches.append({"path": rel, "line": int(parts[1]), "text": parts[2].strip()})
        return web.json_response({"matches": matches})

    async def api_latest(req):
        s = request_session(req)
        if not s:
            return session_not_found()

        def find_latest():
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
                return {"file": rel, "status": st, "mtime": mt}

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
                return {"file": best[1], "status": best[2], "mtime": best[0]}
            return {"file": None}

        return web.json_response(await asyncio.to_thread(find_latest))

    async def api_file(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        rel = req.query.get("path", "").lstrip("/")
        if not rel:
            return web.json_response({"error": "bad request"}, status=400)
        root = os.path.realpath(s.path)
        full = os.path.realpath(os.path.join(root, rel))
        try:
            if os.path.commonpath([root, full]) != root:
                return web.json_response({"error": "forbidden"}, status=403)
        except ValueError:
            return web.json_response({"error": "forbidden"}, status=403)
        if not os.path.isfile(full):
            return web.json_response({"error": "not found"}, status=404)

        def load_file():
            st_info = os.stat(full)
            with open(full, "rb") as f:
                raw = f.read(180_000)
            content = "(Binary file — preview omitted)" if b"\x00" in raw[:2048] else raw.decode("utf-8", errors="replace")
            g = s.git_summary()
            status = g["statuses"].get(rel, "")
            diff = ""
            if g["in_git"]:
                if status == "??" and content != "(Binary file — preview omitted)":
                    raw_lines = content.splitlines()
                    if raw_lines:
                        diff = f"--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(raw_lines)} @@\n" + "\n".join("+" + l for l in raw_lines[:700])
                else:
                    diff = run_ok(["git", "diff", "HEAD", "--color=never", "--", rel], cwd=s.path)
                    if not diff.strip():
                        diff = run_ok(["git", "diff", "--color=never", "--", rel], cwd=s.path)
                    if not diff.strip():
                        diff = run_ok(["git", "diff", "--cached", "--color=never", "--", rel], cwd=s.path)
            return {
                "path": rel, "name": os.path.basename(rel), "ext": os.path.splitext(rel)[1].lower(),
                "status": status, "mtime": st_info.st_mtime, "size": st_info.st_size,
                "content": content, "diff": diff,
            }

        try:
            return web.json_response(await asyncio.to_thread(load_file))
        except OSError as e:
            return web.json_response({"error": str(e)}, status=500)

    async def api_git(req):
        s = request_session(req)
        if not s:
            return session_not_found()

        def payload():
            g = s.git_summary()
            commits = []
            branches = []
            stash_count = 0
            ahead = behind = 0
            if g["in_git"]:
                log_out = run_ok(["git", "log", "-n", "14", "--pretty=format:%h|%ar|%an|%s"], cwd=s.path)
                for l in log_out.splitlines():
                    parts = l.split("|", 3)
                    if len(parts) == 4:
                        commits.append({"hash": parts[0], "ago": parts[1], "author": parts[2], "msg": parts[3]})
                br_out = run_ok(["git", "for-each-ref", "--format=%(refname:short)", "refs/heads"], cwd=s.path)
                branches = [b.strip() for b in br_out.splitlines() if b.strip()]
                st_out = run_ok(["git", "stash", "list"], cwd=s.path)
                stash_count = sum(1 for l in st_out.splitlines() if l.strip())
                ab_out = run_ok(["git", "rev-list", "--left-right", "--count", "HEAD...@{upstream}"], cwd=s.path).strip()
                if ab_out:
                    parts = ab_out.split()
                    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                        ahead, behind = int(parts[0]), int(parts[1])
            return {
                "in_git": g["in_git"], "branch": g["branch"], "ins": g["ins"], "dels": g["dels"],
                "staged": g["staged"], "unstaged": g["unstaged"], "commits": commits,
                "branches": branches, "stash_count": stash_count, "ahead": ahead, "behind": behind,
            }

        return web.json_response(await asyncio.to_thread(payload))

    async def api_git_show(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        h = req.query.get("hash", "")
        if not re.match(r"^[0-9a-fA-F]{4,40}$", h):
            return web.json_response({"error": "invalid hash"}, status=400)
        out = await asyncio.to_thread(
            run_ok, ["git", "show", "--stat", "-p", "--color=never", h], s.path
        )
        return web.json_response({"hash": h, "diff": out[:180_000]})

    async def api_git_action(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        act, err = json_str(body, "action", required=True)
        if err is not None:
            return err
        rel, err = json_str(body, "path")
        if err is not None:
            return err
        timeout = 5.0
        if act == "stage":
            cmd = ["git", "add", "--", rel] if rel else ["git", "add", "-A"]
        elif act == "unstage":
            cmd = ["git", "reset", "HEAD", "--", rel] if rel else ["git", "reset", "HEAD"]
        elif act == "discard" and rel:
            cmd = ["git", "checkout", "--", rel]
        elif act == "commit":
            msg, err = json_str(body, "message")
            if err is not None:
                return err
            msg = msg.strip()
            if not msg:
                return web.json_response({"error": "Empty commit message"}, status=400)
            cmd = ["git", "commit", "-m", msg]
        elif act == "checkout":
            br, err = json_str(body, "branch")
            if err is not None:
                return err
            br = br.strip()
            if not br or not re.match(r"^[a-zA-Z0-9._/-]+$", br):
                return web.json_response({"error": "Invalid branch name"}, status=400)
            cmd = ["git", "checkout", br]
        elif act == "new_branch":
            br, err = json_str(body, "branch")
            if err is not None:
                return err
            br = br.strip()
            if not br or not re.match(r"^[a-zA-Z0-9._/-]+$", br):
                return web.json_response({"error": "Invalid branch name"}, status=400)
            cmd = ["git", "checkout", "-b", br]
        elif act == "pull":
            cmd = ["git", "pull", "--ff-only"]
            timeout = 20.0
        elif act == "push":
            cmd = ["git", "push"]
            timeout = 20.0
        elif act == "stash":
            msg, err = json_str(body, "message")
            if err is not None:
                return err
            msg = msg.strip() or f"mc-stash-{time.strftime('%H%M%S')}"
            cmd = ["git", "stash", "push", "-u", "-m", msg]
        elif act == "stash_pop":
            cmd = ["git", "stash", "pop"]
        else:
            return web.json_response({"error": "invalid action"}, status=400)

        rc, out, err = await asyncio.to_thread(run_cmd, cmd, s.path, timeout)
        if rc == 0:
            s.invalidate_git()
            detail = body.get("branch") or rel or ""
            s.log_event("git", f"git {act} {detail}".strip(), path=rel or None)
            g = await asyncio.to_thread(s.git_summary)
            mc.broadcast("git_update", {
                "session_id": s.id,
                "branch": g.get("branch", ""),
                "in_git": g.get("in_git", False),
                "changed": g.get("changed", 0),
                "ins": g.get("ins", 0),
                "dels": g.get("dels", 0),
                "statuses": g.get("statuses", {}),
                "changed_files": [rel] if rel else [],
            })
            if act in ("commit", "push", "pull", "checkout", "new_branch"):
                mc._notify(f"Git {act}", f"{s.name} ({g.get('branch', '')}): {detail or body.get('message', '')}".strip()[:120], kind="git", session_id=s.id)
            if act == "commit" and s.persyst.installed and s.persyst.db_path().is_file():
                async def _auto_ingest():
                    try:
                        await s.persyst.call_tool("ingest_git_commits", {"repo_path": s.path, "count": 1}, timeout=12.0)
                        s.log_event("persyst", "Auto-ingested latest commit into memory")
                    except Exception:
                        pass
                asyncio.create_task(_auto_ingest())
            return web.json_response({"ok": True, "output": (out or err).strip()})
        return web.json_response({"ok": False, "error": (err or out).strip()}, status=400)

    async def api_stats(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        return web.json_response(await asyncio.to_thread(build_repo_stats, s.path))

    async def api_tokens(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        return web.json_response(await asyncio.to_thread(mc.tokens.snapshot, s.path))

    async def api_mcp_list(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        return web.json_response(await asyncio.to_thread(mc.mcp.list_all, s.path))

    async def api_mcp_add(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        name, err = json_str(body, "name")
        if err is not None:
            return err
        target, err = json_str(body, "target", "both")
        if err is not None:
            return err
        transport, err = json_str(body, "transport", "stdio")
        if err is not None:
            return err
        command, err = json_str(body, "command")
        if err is not None:
            return err
        raw_args = body.get("args", [])
        if isinstance(raw_args, str):
            args = shlex.split(raw_args) if raw_args.strip() else []
        elif isinstance(raw_args, list):
            if not all(isinstance(x, (str, int, float)) or x is None for x in raw_args):
                return _json_error("args must be a list of strings")
            args = [str(x) for x in raw_args if x is not None]
        elif raw_args is None:
            args = []
        else:
            return _json_error("args must be a string or list")
        url, err = json_str(body, "url")
        if err is not None:
            return err
        env = body.get("env", {})
        if env is None:
            env = {}
        if not isinstance(env, dict):
            return _json_error("env must be an object")
        try:
            written = await asyncio.to_thread(
                mc.mcp.add_server, s.path, name, target, transport, command, args, url, env
            )
            s.log_event("mcp", f"Added MCP '{name}' → {', '.join(written)}")
            return web.json_response({"ok": True, "written": written})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_mcp_toggle(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        name, err = json_str(body, "name")
        if err is not None:
            return err
        source_id, err = json_str(body, "source_id")
        if err is not None:
            return err
        try:
            enabled = await asyncio.to_thread(mc.mcp.toggle_server, s.path, name, source_id)
            s.log_event("mcp", f"{'Enabled' if enabled else 'Disabled'} MCP '{name}' ({source_id})")
            return web.json_response({"ok": True, "enabled": enabled})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_mcp_delete(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        name, err = json_str(body, "name")
        if err is not None:
            return err
        source_id, err = json_str(body, "source_id")
        if err is not None:
            return err
        try:
            await asyncio.to_thread(mc.mcp.delete_server, s.path, name, source_id)
            s.log_event("mcp", f"Removed MCP '{name}' ({source_id})")
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_mcp_sync(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        name, err = json_str(body, "name")
        if err is not None:
            return err
        from_source, err = json_str(body, "from_source")
        if err is not None:
            return err
        to_target, err = json_str(body, "to_target")
        if err is not None:
            return err
        try:
            dst = await asyncio.to_thread(mc.mcp.sync_server, s.path, name, from_source, to_target)
            s.log_event("mcp", f"Synced MCP '{name}' → {dst}")
            return web.json_response({"ok": True, "target": dst})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_mcp_test(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        name, err = json_str(body, "name")
        if err is not None:
            return err
        source_id, err = json_str(body, "source_id")
        if err is not None:
            return err
        res = await asyncio.to_thread(mc.mcp.test_server, s.path, name, source_id)
        return web.json_response(res)

    async def api_tasks(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        return web.json_response({"tasks": await asyncio.to_thread(s.detect_tasks)})

    async def api_events(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        return web.json_response({"events": s.events})

    async def api_graph(req):
        s = request_session(req)
        if not s:
            return session_not_found()

        def payload():
            g = s.git_summary()
            return build_graph(s.path, g["statuses"])

        return web.json_response(await asyncio.to_thread(payload))

    async def api_localhost(_req):
        servers = await asyncio.to_thread(scan_localhost)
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
        body, err = await read_json_object(req)
        if err is not None:
            return err
        pid, err = json_int(body, "pid", 0)
        if err is not None:
            return err
        if pid <= 1 or pid == os.getpid():
            return web.json_response({"error": "invalid pid"}, status=400)
        servers = await asyncio.to_thread(scan_localhost)
        if pid not in {sv.get("pid") for sv in servers}:
            return web.json_response({"error": "pid is not a detected dev server"}, status=400)
        try:
            os.kill(pid, signal.SIGTERM)
            s = mc.get_session(None)
            if s:
                s.log_event("port", f"Sent SIGTERM to pid {pid}")
            return web.json_response({"ok": True})
        except OSError as e:
            return web.json_response({"error": str(e)}, status=400)

    async def api_open_url(req):
        data, err = await read_json_object(req)
        if err is not None:
            return err
        url, err = json_str(data, "url")
        if err is not None:
            return err
        url = url.strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            try:
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as e:
                return web.json_response({"error": f"Could not open browser: {e}"}, status=400)
            return web.json_response({"ok": True})
        return web.json_response({"error": "invalid url"}, status=400)

    async def api_open_ghostty(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        try:
            subprocess.Popen(["ghostty", f"--working-directory={s.path}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            return web.json_response({"error": f"Could not launch Ghostty: {e}"}, status=400)
        s.log_event("sys", f"Opened Ghostty in {s.name}")
        return web.json_response({"ok": True})

    async def api_send_input(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        agent, err = json_str(body, "agent", "shell")
        if err is not None:
            return err
        text, err = json_str(body, "text")
        if err is not None:
            return err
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

    def _agents_payload() -> dict:
        custom = mc.store.get_agents()
        custom_ids = {a["id"] for a in custom}
        presets = []
        for pr in AGENT_PRESETS:
            bin_name = pr["command"].split()[0]
            presets.append({
                **pr,
                "installed": bool(shutil.which(bin_name)),
                "added": pr["id"] in custom_ids,
            })
        built_in = [
            {"id": "agy", "label": "Antigravity", "command": "agy", "color": "#e0af68", "installed": bool(shutil.which("agy"))},
            {"id": "opencode", "label": "OpenCode", "command": "opencode", "color": "#bb9af7", "installed": bool(shutil.which("opencode"))},
            {"id": "shell", "label": "Shell", "command": "zsh", "color": "#56d4ff", "installed": True},
        ]
        custom_out = []
        for a in custom:
            bin_name = a["command"].split()[0]
            custom_out.append({**a, "installed": bool(shutil.which(bin_name))})
        return {"built_in": built_in, "custom": custom_out, "presets": presets}

    async def api_agents_get(_req):
        return web.json_response(await asyncio.to_thread(_agents_payload))

    async def api_agents_add(req):
        body, err = await read_json_object(req)
        if err is not None:
            return err
        label, err = json_str(body, "label")
        if err is not None:
            return err
        command, err = json_str(body, "command")
        if err is not None:
            return err
        agent_id = body.get("id")
        if agent_id is not None and not isinstance(agent_id, str):
            return _json_error("id must be a string")
        color = body.get("color")
        if color is not None and not isinstance(color, str):
            return _json_error("color must be a string")
        try:
            rec = mc.store.add_agent(
                label,
                command,
                agent_id=agent_id,
                color=color,
            )
            for s in mc.sessions.values():
                s.ensure_custom_agent(rec)
            payload = await asyncio.to_thread(_agents_payload)
            mc.broadcast("agents_update", payload)
            return web.json_response({"ok": True, "agent": rec, **payload})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_agents_delete(req):
        aid = req.match_info["aid"]
        if not mc.store.delete_agent(aid):
            return web.json_response({"ok": False, "error": "Agent not found or built-in"}, status=400)
        for s in mc.sessions.values():
            s.remove_custom_agent(aid)
        payload = await asyncio.to_thread(_agents_payload)
        mc.broadcast("agents_update", payload)
        return web.json_response({"ok": True, **payload})

    async def api_macros_get(_req):
        return web.json_response({"macros": mc.store.get_macros()})

    async def api_macros_add(req):
        body, err = await read_json_object(req)
        if err is not None:
            return err
        label, err = json_str(body, "label")
        if err is not None:
            return err
        prompt, err = json_str(body, "prompt")
        if err is not None:
            return err
        try:
            rec = mc.store.add_macro(label, prompt)
            return web.json_response({"ok": True, "macro": rec, "macros": mc.store.get_macros()})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_macros_delete(req):
        mid = req.match_info["mid"]
        mc.store.delete_macro(mid)
        return web.json_response({"ok": True, "macros": mc.store.get_macros()})

    async def api_settings_get(_req):
        return web.json_response({"notifications_enabled": mc.store.notifications_enabled()})

    async def api_settings_post(req):
        body, err = await read_json_object(req)
        if err is not None:
            return err
        enabled, err = json_bool(body, "notifications_enabled")
        if err is not None:
            return err
        if enabled is not None:
            mc.store.set_notifications_enabled(enabled)
        return web.json_response({"ok": True, "notifications_enabled": mc.store.notifications_enabled()})

    async def api_ui_state_get(_req):
        return web.json_response({
            "ui_state": mc.store.get_ui_state(),
            "active_path": mc.store.data.get("active_path", ""),
        })

    async def api_ui_state_post(req):
        body, err = await read_json_object(req)
        if err is not None:
            return err
        ui = await asyncio.to_thread(mc.store.update_ui_state, body)
        return web.json_response({"ok": True, "ui_state": ui})

    async def api_architectures(req):
        s = request_session(req)
        if not s:
            return session_not_found()

        def payload():
            g = s.git_summary()
            mcp_info = mc.mcp.list_all(s.path)
            lh = scan_localhost()
            return build_architectures(s.path, g["statuses"], mcp_info.get("servers", []), lh)

        return web.json_response(await asyncio.to_thread(payload))

    async def api_harness_status(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        agent_cwds = {k: v.cwd for k, v in s.ptys.items()}
        wts = await asyncio.to_thread(s.worktrees.list_worktrees, agent_cwds)
        br = await asyncio.to_thread(mc.bridge.status)
        return web.json_response({
            "in_git": s.worktrees.is_git(),
            "repo_path": s.path,
            "worktrees": wts,
            "bridge": br,
            "loop": s.harness_loop.to_dict(),
            "agent_cwds": agent_cwds,
        })

    async def api_worktree_create(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        agent, err = json_str(body, "agent", "opencode")
        if err is not None:
            return err
        if agent not in s.ptys:
            return web.json_response({"error": "invalid agent"}, status=400)
        slug, err = json_str(body, "slug")
        if err is not None:
            return err
        try:
            res = await asyncio.to_thread(s.worktrees.create, agent, slug)
            p = s.ptys[agent]
            p.set_cwd(res["path"])
            loop = asyncio.get_running_loop()
            if p.started and not p.exited:
                p.restart(loop)
            s.log_event("harness", f"Isolated {agent.upper()} in worktree {res['branch']}")
            return web.json_response({"ok": True, "worktree": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_worktree_bind(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        agent, err = json_str(body, "agent")
        if err is not None:
            return err
        wt_path, err = json_str(body, "path", s.path)
        if err is not None:
            return err
        if agent not in s.ptys or not os.path.isdir(wt_path):
            return web.json_response({"ok": False, "error": "invalid agent or worktree path"}, status=400)
        p = s.ptys[agent]
        p.set_cwd(wt_path)
        loop = asyncio.get_running_loop()
        if p.started and not p.exited:
            p.start(loop)
        s.log_event("harness", f"Bound {agent.upper()} cwd → {os.path.basename(wt_path)}")
        return web.json_response({"ok": True, "cwd": p.cwd})

    async def api_worktree_merge(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        branch, err = json_str(body, "branch")
        if err is not None:
            return err
        try:
            out = await asyncio.to_thread(s.worktrees.merge, branch)
            s.invalidate_git()
            s.log_event("harness", f"Merged worktree branch {branch}")
            return web.json_response({"ok": True, "output": out})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_worktree_remove(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        raw_path, err = json_str(body, "path")
        if err is not None:
            return err
        wt_path = os.path.abspath(raw_path)
        loop = asyncio.get_running_loop()
        # Rebind any agent currently pointing at this worktree back to main repo first
        for p in s.ptys.values():
            if os.path.abspath(p.cwd) == wt_path:
                p.set_cwd(s.path)
                if p.started and not p.exited:
                    p.restart(loop)
        try:
            br = await asyncio.to_thread(s.worktrees.remove, wt_path, True)
            s.invalidate_git()
            s.log_event("harness", f"Removed worktree {br}")
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_harness_dispatch(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        agent, err = json_str(body, "agent", "agy")
        if err is not None:
            return err
        prompt, err = json_str(body, "prompt")
        if err is not None:
            return err
        prompt = prompt.strip()
        prefer_api, err = json_bool(body, "prefer_api")
        if err is not None:
            return err
        if prefer_api is None:
            prefer_api = True
        use_persyst, err = json_bool(body, "use_persyst")
        if err is not None:
            return err
        if use_persyst is None:
            use_persyst = True
        persyst_budget, err = json_int(body, "persyst_budget", 2000)
        if err is not None:
            return err
        if agent not in s.ptys or agent == "shell" or not prompt:
            return web.json_response({"ok": False, "error": "Agent and prompt required"}, status=400)

        final_prompt = prompt
        persyst_injected = 0
        if use_persyst and s.persyst.installed and s.persyst.db_path().is_file():
            try:
                ctx_res = await s.persyst.call_tool(
                    "get_optimized_context",
                    {"query": prompt[:320], "max_tokens": max(500, min(persyst_budget, 8000)), "agent_id": agent},
                    timeout=5.0,
                )
                if isinstance(ctx_res, dict) and ctx_res.get("memories") and ctx_res.get("context"):
                    persyst_injected = len(ctx_res["memories"])
                    final_prompt = f"{ctx_res['context']}\n\n[Task]\n{prompt}"
            except Exception:
                pass

        via = "pty"
        detail = {}
        if prefer_api:
            if agent == "agy":
                ok, res = await asyncio.to_thread(mc.bridge.dispatch_agy_conversation, final_prompt, prompt[:48])
                if ok:
                    via, detail = "agy-api", res
            elif agent == "opencode":
                ok, res = await asyncio.to_thread(mc.bridge.dispatch_opencode_http, final_prompt)
                if ok:
                    via, detail = "opencode-api", res

        if via == "pty":
            await s.send_agent_prompt(agent, final_prompt)

        extra = f" (+{persyst_injected} Persyst memories)" if persyst_injected else ""
        s.log_event("harness", f"Dispatched via {via} to {agent.upper()}{extra}: {prompt[:40]}")
        return web.json_response({"ok": True, "via": via, "persyst_injected": persyst_injected, "detail": detail})

    # ── PERSYST / SCOPEKEEP PROJECT MEMORY APIs ──
    PERSYST_CONTEXT_START = "<!-- PERSYST_CONTEXT_START -->"
    PERSYST_CONTEXT_END = "<!-- PERSYST_CONTEXT_END -->"
    PERSYST_RULES_TEMPLATE = (
        "# ScopeKeep / Persyst Project Memory\n\n"
        "## Active Context (Read First — Zero Extra Tool Calls)\n"
        "Check this block before calling `search_memories` or `get_optimized_context`. "
        "If the rule, decision, or architecture fact you need is already here (or visible in the files you are reading), "
        "**do NOT call Persyst search tools** — avoid extra tool-call roundtrips.\n\n"
        "<!-- PERSYST_CONTEXT_START -->\n"
        "<!-- PERSYST_CONTEXT_END -->\n\n"
        "## Disciplined Memory Usage\n"
        "- **Recall**: Call `search_memories` only when you need cross-session history, prior decisions, or gotchas not in Active Context or the current files.\n"
        "- **Save**: Call `add_memory` only for durable architecture decisions, non-obvious platform pitfalls, or explicit user rules. Never store trivial Q&A, secrets, or facts already obvious from code.\n"
    )

    def _persyst_rules_status(proj: str) -> dict:
        if not proj:
            return {"found": False, "file": ""}
        pp = Path(proj)
        candidates = (
            pp / ".agents" / "AGENTS.md",
            pp / ".cursor" / "rules" / "scopekeep.mdc",
            pp / ".github" / "copilot-instructions.md",
            pp / ".cursorrules",
            pp / ".scopekeeprules.md",
        )
        for fp in candidates:
            if not fp.is_file():
                continue
            try:
                raw = fp.read_text(encoding="utf-8", errors="ignore")
                if PERSYST_CONTEXT_START in raw and PERSYST_CONTEXT_END in raw:
                    return {"found": True, "file": str(fp.relative_to(pp))}
            except OSError:
                pass
        return {"found": False, "file": ""}

    def _ensure_persyst_rules_file(proj: str) -> dict:
        pp = Path(proj)
        target = pp / ".agents" / "AGENTS.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            existing = target.read_text(encoding="utf-8", errors="ignore")
            if PERSYST_CONTEXT_START in existing and PERSYST_CONTEXT_END in existing:
                return {"created": False, "updated": False, "file": ".agents/AGENTS.md"}
            merged = existing.rstrip() + "\n\n" + PERSYST_RULES_TEMPLATE
            target.write_text(merged, encoding="utf-8")
            return {"created": False, "updated": True, "file": ".agents/AGENTS.md"}
        target.write_text(PERSYST_RULES_TEMPLATE, encoding="utf-8")
        return {"created": True, "updated": False, "file": ".agents/AGENTS.md"}

    def _schedule_persyst_rules_sync(s: ProjectSession):
        if not s.persyst.installed:
            return
        if not _persyst_rules_status(s.path).get("found"):
            return

        async def _collect_active_memories():
            collected = []
            seen = set()
            fetched = False
            for tool in ("get_important_memories", "get_recent_memories"):
                try:
                    res = await s.persyst.call_tool(tool, {"limit": 24}, timeout=12.0)
                except Exception:
                    continue
                fetched = True
                for item in _memory_items(res):
                    if not isinstance(item, dict):
                        continue
                    key = item.get("id")
                    if key is None:
                        key = item.get("content")
                    if key in seen:
                        continue
                    seen.add(key)
                    collected.append(item)
            return fetched, collected

        async def _sync():
            try:
                # ScopeKeep's add_memory path rewrites AGENTS.md from one fixed
                # query. Wait for that updater, then write the full active set.
                await asyncio.sleep(0.45)
                fetched, collected = await _collect_active_memories()
                if not fetched:
                    return
                context_md = format_persyst_active_context(collected)
                await asyncio.to_thread(write_persyst_rules_context, s.path, context_md)
                await asyncio.sleep(0.45)
                fetched, collected = await _collect_active_memories()
                if fetched:
                    context_md = format_persyst_active_context(collected)
                    await asyncio.to_thread(write_persyst_rules_context, s.path, context_md)
            except Exception:
                pass

        asyncio.create_task(_sync())

    def _persyst_mcp_wired(proj: str) -> dict:
        info = mc.mcp.list_all(proj)
        agy_ok = any(sv["name"] in ("scopekeep", "persyst") and sv["harness"] == "agy" and sv["enabled"] for sv in info["servers"])
        oc_ok = any(sv["name"] in ("scopekeep", "persyst") and sv["harness"] == "opencode" and sv["enabled"] for sv in info["servers"])
        cur_root = canonical_workspace_id(proj)[0] if proj else ""
        pinned_root = ""
        pinned_sources: List[str] = []
        for spec in mc.mcp._config_specs(proj):
            if spec["id"] not in ("agy-global", "opencode-global"):
                continue
            data = _load_json_safe(spec["path"])
            if not data:
                continue
            entries = mc.mcp._opencode_entries(data) if spec["schema"] == "opencode" else (data.get("mcpServers") or {})
            if not isinstance(entries, dict):
                continue
            for name in ("scopekeep", "persyst"):
                cfg = entries.get(name)
                if not isinstance(cfg, dict) or cfg.get("disabled") is True or cfg.get("enabled") is False:
                    continue
                env_map = cfg.get("environment") if spec["schema"] == "opencode" else cfg.get("env")
                if not isinstance(env_map, dict):
                    continue
                raw_pin = (
                    env_map.get("SCOPEKEEP_WORKSPACE_ROOT")
                    or env_map.get("PERSYST_WORKSPACE_ROOT")
                    or env_map.get("PERSYST_PROJECT_ROOT")
                    or ""
                )
                pin_canon = canonical_workspace_id(str(raw_pin))[0] if raw_pin else ""
                if (pin_canon and cur_root and pin_canon != cur_root) or env_map.get("PERSYST_PROJECT"):
                    if not pinned_root:
                        pinned_root = pin_canon or str(env_map.get("PERSYST_PROJECT") or "")
                    pinned_sources.append(spec["label"])
        return {
            "agy": agy_ok,
            "opencode": oc_ok,
            "pinned_root": pinned_root,
            "pinned_sources": pinned_sources,
        }

    async def api_persyst_overview(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        sort_by = req.query.get("sort", "recent")
        eager = req.query.get("eager", "0") == "1"
        st = s.persyst.status_info()
        wired = await asyncio.to_thread(_persyst_mcp_wired, s.path)
        rules = await asyncio.to_thread(_persyst_rules_status, s.path)
        memories = []
        stats = []
        roi = None
        error = ""
        if st["installed"] and (eager or st["running"]):
            try:
                tool = "get_important_memories" if sort_by == "important" else "get_recent_memories"
                mres = await s.persyst.call_tool(tool, {"limit": 20}, timeout=15.0)
                if isinstance(mres, dict):
                    memories = mres.get("memories") or mres.get("results") or []
                sres = await s.persyst.call_tool("get_agent_stats", {}, timeout=8.0)
                if isinstance(sres, dict):
                    stats = sres.get("stats") or []
                try:
                    rres = await s.persyst.call_tool("get_token_savings", {}, timeout=8.0)
                    if isinstance(rres, dict) and not rres.get("error"):
                        roi = rres
                except Exception:
                    roi = None
                st = s.persyst.status_info()
            except Exception as e:
                error = str(e)
        return web.json_response({
            "status": st,
            "mcp_wired": wired,
            "rules": rules,
            "memories": memories,
            "stats": stats,
            "roi": roi,
            "error": error,
        })

    async def api_persyst_search(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        q = req.query.get("q", "").strip()
        mode = req.query.get("mode", "rrf")
        if mode not in ("rrf", "hybrid", "bm25", "vector"):
            mode = "rrf"
        if not q:
            return web.json_response({"results": []})
        try:
            res = await s.persyst.call_tool("search_memories", {"query": q, "mode": mode, "limit": 12}, timeout=15.0)
            items = (res.get("results") or res.get("memories") or []) if isinstance(res, dict) else []
            return web.json_response({"ok": True, "results": items, "attestation": res.get("attestation") if isinstance(res, dict) else None})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e), "results": []}, status=400)

    async def api_persyst_add(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        content, err = json_str(body, "content")
        if err is not None:
            return err
        content = content.strip()
        if not content:
            return web.json_response({"ok": False, "error": "Memory content is required"}, status=400)
        importance, err = json_number(body, "importance", 0.85)
        if err is not None:
            return err
        importance = max(0.0, min(1.0, importance))
        auto_supersede, err = json_bool(body, "auto_supersede")
        if err is not None:
            return err
        if auto_supersede is None:
            auto_supersede = True
        try:
            res = await s.persyst.call_tool(
                "add_memory",
                {
                    "content": content,
                    "agent_id": "mission-control",
                    "importance": importance,
                    "shared": True,
                    "auto_supersede": auto_supersede,
                },
                timeout=15.0,
            )
            s.log_event("persyst", f"Saved memory: {content[:54]}")
            _schedule_persyst_rules_sync(s)
            mc.broadcast("persyst_update", {"session_id": s.id})
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_delete(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        raw_id = body.get("id")
        if isinstance(raw_id, bool) or raw_id is None:
            return web.json_response({"ok": False, "error": "Invalid memory id"}, status=400)
        if isinstance(raw_id, int):
            mid = raw_id
        elif isinstance(raw_id, str) and raw_id.strip().isdigit():
            mid = int(raw_id.strip())
        else:
            return web.json_response({"ok": False, "error": "Invalid memory id"}, status=400)
        try:
            res = await s.persyst.call_tool("delete_memory", {"id": mid}, timeout=10.0)
            s.log_event("persyst", f"Deleted memory #{mid}")
            _schedule_persyst_rules_sync(s)
            mc.broadcast("persyst_update", {"session_id": s.id})
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_context(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        query, err = json_str(body, "query")
        if err is not None:
            return err
        query = query.strip()
        if not query:
            return web.json_response({"ok": False, "error": "Query is required"}, status=400)
        max_tokens, err = json_int(body, "max_tokens", 3000)
        if err is not None:
            return err
        max_tokens = max(500, min(max_tokens, 12000))
        agent_id, err = json_str(body, "agent_id", "mission-control")
        if err is not None:
            return err
        try:
            res = await s.persyst.call_tool(
                "get_optimized_context",
                {"query": query, "max_tokens": max_tokens, "agent_id": agent_id},
                timeout=15.0,
            )
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_file_history(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        rel = req.query.get("path", "").strip()
        if not rel:
            return web.json_response({"ok": False, "memories": []})
        try:
            res = await s.persyst.call_tool("get_file_history", {"file_path": rel}, timeout=12.0)
            items = (res.get("memories") or res.get("history") or res.get("results") or []) if isinstance(res, dict) else []
            if not items and "/" in rel:
                alt = await s.persyst.call_tool("get_file_history", {"file_path": os.path.basename(rel)}, timeout=10.0)
                if isinstance(alt, dict) and (alt.get("memories") or alt.get("history") or alt.get("results")):
                    res = alt
            return web.json_response({"ok": True, "path": rel, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e), "result": {}}, status=400)

    async def api_persyst_reconnect(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        try:
            st = await s.persyst.reconnect()
            s.log_event("persyst", f"Reconnected project memory ({st.get('workspace_id', '')})")
            return web.json_response({"ok": True, "status": st})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_ingest(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        count, err = json_int(body, "count", 20)
        if err is not None:
            return err
        count = max(1, min(count, 100))
        try:
            res = await s.persyst.call_tool("ingest_git_commits", {"repo_path": s.path, "count": count}, timeout=25.0)
            s.log_event("persyst", f"Ingested up to {count} git commits into memory")
            _schedule_persyst_rules_sync(s)
            mc.broadcast("persyst_update", {"session_id": s.id})
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_watch(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        try:
            res = await s.persyst.call_tool("watch_git_repo", {"repo_path": s.path}, timeout=12.0)
            s.log_event("persyst", f"Persyst watching git repo {s.name}")
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_consolidate(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        try:
            res = await s.persyst.call_tool("consolidate_memories", {}, timeout=20.0)
            s.log_event("persyst", "Ran Persyst memory consolidation review")
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_roi(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        if not s.persyst.installed:
            return web.json_response({"ok": False, "roi": None})
        try:
            res = await s.persyst.call_tool("get_token_savings", {}, timeout=12.0)
            if isinstance(res, dict) and res.get("error"):
                return web.json_response({"ok": False, "error": res["error"], "roi": None}, status=400)
            return web.json_response({"ok": True, "roi": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e), "roi": None}, status=400)

    async def api_persyst_optimize(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        try:
            res = await s.persyst.call_tool("optimize_token_budget", {}, timeout=25.0)
            trimmed = int((res or {}).get("rules_tokens_saved_per_turn") or 0) if isinstance(res, dict) else 0
            s.log_event("persyst", f"Optimized Persyst token budget (-{trimmed} tok/turn in rules)")
            _schedule_persyst_rules_sync(s)
            mc.broadcast("persyst_update", {"session_id": s.id})
            return web.json_response({"ok": True, "result": res})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    def _wire_persyst_targets(proj: str, target: str, cmd: str, args: List[str]) -> List[str]:
        if target == "both":
            written: List[str] = []
            written.extend(mc.mcp.add_server(proj, "scopekeep", "agy-global", "stdio", cmd, args, "", {}))
            written.extend(mc.mcp.add_server(proj, "scopekeep", "opencode-global", "stdio", cmd, args, "", {"SCOPEKEEP_TOOLSET": "compact"}))
            return written
        env_map = {"SCOPEKEEP_TOOLSET": "compact"} if target in ("opencode-global", "opencode-workspace") else {}
        return mc.mcp.add_server(proj, "scopekeep", target, "stdio", cmd, args, "", env_map)

    async def api_persyst_wire_mcp(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        target, err = json_str(body, "target", "both")
        if err is not None:
            return err
        spec = find_persyst_command()
        if not spec:
            return web.json_response({"ok": False, "error": "Persyst installation not found"}, status=400)
        cmd, args, _ = spec
        try:
            written = await asyncio.to_thread(_wire_persyst_targets, s.path, target, cmd, args)
            s.log_event("persyst", f"Wired Persyst MCP → {', '.join(written)}")
            return web.json_response({"ok": True, "written": written})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_persyst_init_workspace(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        spec = find_persyst_command()
        if not spec:
            return web.json_response({"ok": False, "error": "Persyst installation not found"}, status=400)
        cmd, args, _ = spec
        try:
            wired = await asyncio.to_thread(_persyst_mcp_wired, s.path)
            written: List[str] = []
            if not wired.get("agy") or not wired.get("opencode") or wired.get("pinned_root"):
                written = await asyncio.to_thread(_wire_persyst_targets, s.path, "both", cmd, args)
            rules_res = await asyncio.to_thread(_ensure_persyst_rules_file, s.path)
            opt_res = await s.persyst.call_tool("optimize_token_budget", {}, timeout=25.0)
            _schedule_persyst_rules_sync(s)
            s.log_event("persyst", f"Initialized native Persyst rules ({rules_res.get('file', '.agents/AGENTS.md')})")
            mc.broadcast("persyst_update", {"session_id": s.id})
            return web.json_response({
                "ok": True,
                "written_mcp": written,
                "rules": rules_res,
                "optimization": opt_res,
            })
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_harness_loop_start(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        body, err = await read_json_object(req)
        if err is not None:
            return err
        agent, err = json_str(body, "agent", "agy")
        if err is not None:
            return err
        command, err = json_str(body, "command")
        if err is not None:
            return err
        command = command.strip()
        max_retries, err = json_int(body, "max_retries", 3)
        if err is not None:
            return err
        token_budget, err = json_int(body, "token_budget", 0)
        if err is not None:
            return err
        try:
            loop = asyncio.get_running_loop()
            s.harness_loop.start(loop, agent, command, max_retries=max_retries, token_budget=token_budget)
            return web.json_response({"ok": True, "loop": s.harness_loop.to_dict()})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)

    async def api_harness_loop_stop(req):
        s = request_session(req)
        if not s:
            return session_not_found()
        s.harness_loop.stop()
        return web.json_response({"ok": True, "loop": s.harness_loop.to_dict()})

    async def ws_pty(req):
        sid = req.match_info["sid"]
        agent = req.match_info["agent"]
        s = mc.get_session(sid)
        if not s:
            return web.Response(status=404, text="session not found")
        if agent not in s.ptys:
            return web.Response(status=404)

        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(req)

        p = s.ptys[agent]
        loop = asyncio.get_running_loop()
        init_cols = init_rows = None
        try:
            if "cols" in req.query and "rows" in req.query:
                init_cols = max(20, min(int(req.query["cols"]), 400))
                init_rows = max(5, min(int(req.query["rows"]), 150))
        except (TypeError, ValueError):
            init_cols = init_rows = None

        was_running = p.started and not p.exited
        if not was_running:
            if init_cols and init_rows:
                p.cols = init_cols
                p.rows = init_rows
            p.start(loop)

        p.clients.add(ws)
        if was_running:
            if p.in_alt_screen:
                # Never replay a truncated raw ring buffer into an alt-screen TUI
                # like OpenCode (causes broken right-edge borders & lost mouse mode).
                restore_seq = p.mode_restore_sequence()
                await ws.send_str(restore_seq + "\x1b[2J\x1b[H")
                if init_cols and init_rows and (init_cols != p.cols or init_rows != p.rows):
                    p.resize(init_cols, init_rows)
                else:
                    p.nudge_repaint()
            else:
                replay = p.replay_text()
                if replay:
                    await ws.send_str(replay)
                if init_cols and init_rows and (init_cols != p.cols or init_rows != p.rows):
                    p.resize(init_cols, init_rows)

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
                            elif ctype == "redraw":
                                p.nudge_repaint()
                            elif ctype == "restart":
                                r_cols = ctrl.get("cols")
                                r_rows = ctrl.get("rows")
                                p.restart(loop, cols=r_cols, rows=r_rows)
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
    app.router.add_get("/favicon.svg", favicon)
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
    app.router.add_get("/api/tokens", api_tokens)
    app.router.add_get("/api/mcp", api_mcp_list)
    app.router.add_post("/api/mcp/add", api_mcp_add)
    app.router.add_post("/api/mcp/toggle", api_mcp_toggle)
    app.router.add_post("/api/mcp/delete", api_mcp_delete)
    app.router.add_post("/api/mcp/sync", api_mcp_sync)
    app.router.add_post("/api/mcp/test", api_mcp_test)
    app.router.add_get("/api/tasks", api_tasks)
    app.router.add_get("/api/events", api_events)
    app.router.add_get("/api/graph", api_graph)
    app.router.add_get("/api/localhost", api_localhost)
    app.router.add_post("/api/kill-port", api_kill_port)
    app.router.add_post("/api/open-url", api_open_url)
    app.router.add_post("/api/open-ghostty", api_open_ghostty)
    app.router.add_post("/api/send-input", api_send_input)
    app.router.add_get("/api/agents", api_agents_get)
    app.router.add_post("/api/agents", api_agents_add)
    app.router.add_delete("/api/agents/{aid}", api_agents_delete)
    app.router.add_get("/api/macros", api_macros_get)
    app.router.add_post("/api/macros", api_macros_add)
    app.router.add_delete("/api/macros/{mid}", api_macros_delete)
    app.router.add_get("/api/settings", api_settings_get)
    app.router.add_post("/api/settings", api_settings_post)
    app.router.add_get("/api/ui-state", api_ui_state_get)
    app.router.add_post("/api/ui-state", api_ui_state_post)
    app.router.add_get("/api/architectures", api_architectures)
    app.router.add_get("/api/harness", api_harness_status)
    app.router.add_post("/api/worktrees/create", api_worktree_create)
    app.router.add_post("/api/worktrees/bind", api_worktree_bind)
    app.router.add_post("/api/worktrees/merge", api_worktree_merge)
    app.router.add_post("/api/worktrees/remove", api_worktree_remove)
    app.router.add_post("/api/harness/dispatch", api_harness_dispatch)
    app.router.add_post("/api/harness/loop/start", api_harness_loop_start)
    app.router.add_post("/api/harness/loop/stop", api_harness_loop_stop)
    app.router.add_get("/api/persyst/overview", api_persyst_overview)
    app.router.add_get("/api/persyst/search", api_persyst_search)
    app.router.add_post("/api/persyst/add", api_persyst_add)
    app.router.add_post("/api/persyst/delete", api_persyst_delete)
    app.router.add_post("/api/persyst/context", api_persyst_context)
    app.router.add_get("/api/persyst/file-history", api_persyst_file_history)
    app.router.add_post("/api/persyst/ingest", api_persyst_ingest)
    app.router.add_post("/api/persyst/watch", api_persyst_watch)
    app.router.add_post("/api/persyst/consolidate", api_persyst_consolidate)
    app.router.add_get("/api/persyst/roi", api_persyst_roi)
    app.router.add_post("/api/persyst/optimize", api_persyst_optimize)
    app.router.add_post("/api/persyst/wire-mcp", api_persyst_wire_mcp)
    app.router.add_post("/api/persyst/init-workspace", api_persyst_init_workspace)
    app.router.add_post("/api/persyst/reconnect", api_persyst_reconnect)
    async def api_notifications(_req):
        return web.json_response({
            "notifications": mc.notifications,
            "notifications_enabled": mc.store.notifications_enabled(),
        })

    async def api_notifications_clear(_req):
        mc.notifications.clear()
        return web.json_response({"ok": True})

    async def ws_live(req):
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(req)
        mc.live_clients.add(ws)
        try:
            await ws.send_str(json.dumps({
                "type": "hello",
                "notifications": mc.notifications[:20],
                "notifications_enabled": mc.store.notifications_enabled(),
            }))
            async for msg in ws:
                if msg.type == WSMsgType.TEXT and msg.data == "ping":
                    await ws.send_str(json.dumps({"type": "pong"}))
        finally:
            mc.live_clients.discard(ws)
        return ws

    async def _on_startup(_app):
        mc.start_watcher(asyncio.get_running_loop())

    async def _on_cleanup(_app):
        mc.stop_watcher()
        for ws in list(mc.live_clients):
            try:
                await ws.close()
            except Exception:
                pass
        mc.live_clients.clear()

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)

    app.router.add_get("/api/notifications", api_notifications)
    app.router.add_post("/api/notifications/clear", api_notifications_clear)
    app.router.add_get("/ws/live", ws_live)
    app.router.add_get("/ws/pty/{sid}/{agent}", ws_pty)
    app.router.add_static("/static", STATIC_DIR)
    return app


async def start_server(initial_dir: str, port: int = 0, restore_saved: bool = True):
    global SELF_PORT
    mc = MissionControlServer(initial_dir, restore_saved=restore_saved)
    app = create_app(mc)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    actual_port = site._server.sockets[0].getsockname()[1]
    SELF_PORT = actual_port
    return mc, runner, actual_port


def _run_web_cli():
    parser = argparse.ArgumentParser(description="Mission Control headless web server")
    parser.add_argument("directory", nargs="?", default=os.getcwd(), help="Project directory")
    parser.add_argument("--web", action="store_true", help="Run in headless web browser mode")
    parser.add_argument("--port", type=int, default=0, help="Port to bind on 127.0.0.1 (0 = ephemeral)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open browser")
    args = parser.parse_args()

    target = os.path.abspath(os.path.expanduser(args.directory))
    if not os.path.isdir(target):
        print(f"Not a directory: {args.directory}", file=sys.stderr)
        sys.exit(1)

    async def run():
        mc, runner, port = await start_server(target, port=args.port)
        url = f"http://127.0.0.1:{port}/?token={mc.auth_token}"
        print(f"✦ Mission Control Web Mode running for {target}")
        print(f"  URL: {url}", flush=True)
        if not args.no_open:
            if shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                webbrowser.open(url)
        stop_evt = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_evt.set)
            except NotImplementedError:
                pass
        await stop_evt.wait()
        mc.close_all()
        await runner.cleanup()

    asyncio.run(run())


if __name__ == "__main__":
    _run_web_cli()
