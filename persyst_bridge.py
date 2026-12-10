#!/usr/bin/env python3
"""Persistent MCP stdio JSON-RPC 2.0 client for Persyst / ScopeKeep."""

import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def canonical_workspace_id(workspace_path: str) -> Tuple[str, str]:
    """Match ScopeKeep's canonical repo-root hash (`ws_<sha256[:20]>`)."""
    resolved = os.path.abspath(os.path.expanduser(workspace_path or os.getcwd()))
    try:
        canonical = os.path.realpath(resolved)
    except OSError:
        canonical = resolved
    canonical = canonical.replace("\\", "/").rstrip("/") or "/"
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    return canonical, f"ws_{digest}"


def find_persyst_command() -> Optional[Tuple[str, List[str], str]]:
    """Locate Persyst / ScopeKeep executable: returns (cmd, args, label)."""
    env_home = os.environ.get("SCOPEKEEP_HOME") or os.environ.get("PERSYST_HOME")
    candidates: List[Path] = []
    if env_home:
        candidates.append(Path(env_home) / "index.js")
    home = Path.home()
    repo_dir = Path(__file__).resolve().parent
    candidates.extend([
        home / "persyst" / "index.js",
        home / "Projects" / "persyst" / "index.js",
        home / ".local" / "share" / "scopekeep" / "index.js",
        repo_dir / ".persyst" / "index.js",
        home / "scopekeep" / "index.js",
        home / "Projects" / "scopekeep" / "index.js",
    ])
    node_bin = shutil.which("node")
    if node_bin:
        for idx in candidates:
            if idx.is_file():
                return node_bin, [str(idx)], str(idx).replace(str(home), "~")
    sk_bin = shutil.which("scopekeep")
    if sk_bin:
        return sk_bin, [], sk_bin
    return None


def _parse_mcp_result(result: dict) -> Any:
    """Extract structured JSON or plain text from an MCP tools/call result."""
    if not isinstance(result, dict):
        return result
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    content = result.get("content")
    if isinstance(content, list):
        texts = [
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        joined = "\n".join(t for t in texts if t).strip()
        if not joined:
            return {}
        try:
            return json.loads(joined)
        except Exception:
            return {"text": joined}
    return result


class PersystBridge:
    """Lazy, persistent MCP stdio client bound to one workspace's ScopeKeep DB."""

    def __init__(self, workspace_path: str):
        self.workspace_root, self.workspace_id = canonical_workspace_id(workspace_path)
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._lock = asyncio.Lock()
        self._req_id = 0
        self._initialized = False
        self._started_at = 0.0
        self._last_error = ""
        self._last_tool_at = 0.0
        self._last_latency_ms = 0
        self._stderr_tail: List[str] = []
        self._stderr_task: Optional[asyncio.Task] = None
        self._cmd_spec = find_persyst_command()

    @property
    def installed(self) -> bool:
        if self._cmd_spec is None:
            self._cmd_spec = find_persyst_command()
        return self._cmd_spec is not None

    def db_path(self) -> Path:
        explicit = os.environ.get("SCOPEKEEP_DB") or os.environ.get("PERSYST_DB")
        if explicit:
            return Path(explicit)
        modern = Path.home() / ".scopekeep" / "workspaces" / self.workspace_id / "scopekeep.db"
        if modern.is_file():
            return modern
        env_dir = os.environ.get("SCOPEKEEP_DIR") or os.environ.get("PERSYST_DIR")
        if env_dir:
            alt = Path(env_dir) / "workspaces" / self.workspace_id / "scopekeep.db"
            if alt.is_file():
                return alt
        return modern

    def status_info(self) -> dict:
        if self._cmd_spec is None:
            self._cmd_spec = find_persyst_command()
        dbp = self.db_path()
        running = self._proc is not None and self._proc.returncode is None and self._initialized
        return {
            "installed": self._cmd_spec is not None,
            "entry": self._cmd_spec[2] if self._cmd_spec else "",
            "command": self._cmd_spec[0] if self._cmd_spec else "",
            "args": self._cmd_spec[1] if self._cmd_spec else [],
            "running": running,
            "workspace_root": self.workspace_root,
            "workspace_id": self.workspace_id,
            "db_exists": dbp.is_file(),
            "db_size_kb": round(dbp.stat().st_size / 1024.0, 1) if dbp.is_file() else 0.0,
            "last_error": self._last_error,
            "last_tool_at": self._last_tool_at,
            "last_latency_ms": self._last_latency_ms,
        }

    async def _drain_stderr(self, stream: asyncio.StreamReader):
        try:
            while True:
                line = await stream.readline()
                if not line:
                    break
                txt = line.decode("utf-8", errors="ignore").strip()
                if txt:
                    self._stderr_tail.append(txt[:200])
                    if len(self._stderr_tail) > 20:
                        self._stderr_tail = self._stderr_tail[-20:]
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def _ensure_started(self):
        if self._proc is not None and self._proc.returncode is None and self._initialized:
            return
        await self._close_unlocked()
        self._cmd_spec = find_persyst_command()
        if not self._cmd_spec:
            raise RuntimeError("Persyst / ScopeKeep not found (expected ~/persyst/index.js or `scopekeep` in PATH)")

        cmd, args, _ = self._cmd_spec
        env = os.environ.copy()
        env["SCOPEKEEP_WORKSPACE_ROOT"] = self.workspace_root
        env["PERSYST_WORKSPACE_ROOT"] = self.workspace_root
        env["SCOPEKEEP_TOOLSET"] = "full"
        env["NODE_NO_WARNINGS"] = "1"
        self._stderr_tail = []

        self._proc = await asyncio.create_subprocess_exec(
            cmd, *args,
            cwd=self.workspace_root if os.path.isdir(self.workspace_root) else None,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=4 * 1024 * 1024,  # 4MB line buffer prevents LimitOverrunError on large JSON-RPC replies
        )
        if self._proc.stderr is not None:
            self._stderr_task = asyncio.create_task(self._drain_stderr(self._proc.stderr))
        self._initialized = False
        self._started_at = time.time()

        # Perform MCP initialize handshake
        init_res = await self._rpc_unlocked(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mission-control", "version": "3.0.0"},
            },
            timeout=20.0,
        )
        if "error" in init_res:
            err = str(init_res["error"])
            self._last_error = err
            await self._close_unlocked()
            raise RuntimeError(f"Persyst MCP initialize failed: {err}")

        # Send initialized notification
        await self._write_msg({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True
        self._last_error = ""

    async def _write_msg(self, payload: dict):
        if not self._proc or not self._proc.stdin:
            raise RuntimeError("Persyst process not running")
        raw = (json.dumps(payload) + "\n").encode("utf-8")
        self._proc.stdin.write(raw)
        await self._proc.stdin.drain()

    async def _read_response_for(self, target_id: int, timeout: float) -> dict:
        if not self._proc or not self._proc.stdout:
            raise RuntimeError("Persyst process not running")
        deadline = time.time() + timeout
        while True:
            rem = deadline - time.time()
            if rem <= 0:
                raise asyncio.TimeoutError("Timed out waiting for Persyst MCP response")
            line = await asyncio.wait_for(self._proc.stdout.readline(), timeout=rem)
            if not line:
                err_tail = " | ".join(self._stderr_tail[-3:])
                raise RuntimeError(f"Persyst process closed stdout{': ' + err_tail if err_tail else ''}")
            text = line.decode("utf-8", errors="ignore").strip()
            if not text or not text.startswith("{"):
                continue
            try:
                msg = json.loads(text)
            except Exception:
                continue
            if msg.get("id") == target_id:
                return msg

    async def _rpc_unlocked(self, method: str, params: dict, timeout: float = 15.0) -> dict:
        self._req_id += 1
        rid = self._req_id
        await self._write_msg({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return await self._read_response_for(rid, timeout=timeout)

    async def reconnect(self) -> dict:
        async with self._lock:
            await self._close_unlocked()
            self._last_error = ""
            await self._ensure_started()
            return self.status_info()

    async def call_tool(self, name: str, arguments: Optional[dict] = None, timeout: float = 18.0) -> Any:
        async with self._lock:
            last_exc: Optional[Exception] = None
            resp = None
            for attempt in range(2):
                t0 = time.time()
                try:
                    await self._ensure_started()
                    resp = await self._rpc_unlocked(
                        "tools/call",
                        {"name": name, "arguments": arguments or {}},
                        timeout=timeout,
                    )
                    self._last_latency_ms = int((time.time() - t0) * 1000)
                    last_exc = None
                    break
                except Exception as e:
                    last_exc = e
                    self._last_error = str(e)
                    await self._close_unlocked()
                    if attempt == 0:
                        await asyncio.sleep(0.15)
            if last_exc is not None or resp is None:
                raise last_exc or RuntimeError("Persyst call failed")

            if "error" in resp:
                err = resp["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                self._last_error = str(msg)
                raise RuntimeError(str(msg))

            result = resp.get("result") or {}
            parsed = _parse_mcp_result(result)
            if result.get("isError"):
                err_txt = parsed.get("text") if isinstance(parsed, dict) else str(parsed)
                self._last_error = str(err_txt)
                raise RuntimeError(str(err_txt))
            self._last_error = ""
            self._last_tool_at = time.time()
            return parsed

    async def _close_unlocked(self):
        if self._stderr_task is not None and not self._stderr_task.done():
            self._stderr_task.cancel()
        self._stderr_task = None
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            if proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    async def reap_if_idle(self, idle_seconds: float = 180.0) -> bool:
        """Terminate idle Node MCP subprocess to reclaim ~35-45MB RAM when unused."""
        if self._proc is None or self._proc.returncode is not None:
            return False
        last_act = max(self._last_tool_at, self._started_at)
        if last_act <= 0 or (time.time() - last_act) < idle_seconds:
            return False
        if self._lock.locked():
            return False
        async with self._lock:
            last_act = max(self._last_tool_at, self._started_at)
            if self._proc is not None and self._proc.returncode is None and (time.time() - last_act) >= idle_seconds:
                await self._close_unlocked()
                return True
        return False

    def close_sync(self):
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except Exception:
                pass
