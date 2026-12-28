"""Regression tests for the Linux test-pass bugs."""

import asyncio
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from server import (  # noqa: E402
    MissionControlServer,
    create_app,
    format_persyst_active_context,
    write_persyst_rules_context,
)


MC = REPO / "bin" / "mc"


def _git_init(path: Path):
    subprocess.run(["git", "init"], cwd=path, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.email", "mc@example.test"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Mission Control"], cwd=path, check=True)
    (path / "README").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "README"], cwd=path, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class ApiRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.proj_a = self.root / "proj-a"
        self.proj_b = self.root / "proj-b"
        self.proj_a.mkdir()
        self.proj_b.mkdir()
        (self.proj_a / "a.py").write_text("print('a')\n", encoding="utf-8")
        (self.proj_b / "a.py").write_text("print('b')\n", encoding="utf-8")
        _git_init(self.proj_a)
        _git_init(self.proj_b)
        (self.proj_a / "a.py").write_text("print('a-changed')\n", encoding="utf-8")
        (self.proj_b / "a.py").write_text("print('b-changed')\n", encoding="utf-8")

        self._env = mock.patch.dict(
            os.environ,
            {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config")},
        )
        self._env.start()
        self.mc = MissionControlServer(
            str(self.proj_a),
            restore_saved=False,
            state_path=self.home / "state.json",
        )
        self.session_a = self.mc.order[0]
        self.session_b = self.mc.add_session(str(self.proj_b), persist=False).id
        self.client = TestClient(TestServer(create_app(self.mc)))
        await self.client.start_server()
        self.token = self.mc.auth_token

    async def asyncTearDown(self):
        await self.client.close()
        self.mc.close_all()
        self._env.stop()
        self._tmp.cleanup()

    def _headers(self, json_body=True):
        headers = {"X-MC-Token": self.token}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    async def _get(self, path):
        return await self.client.get(path, headers=self._headers(json_body=False))

    async def _post(self, path, body=None, raw=None):
        if raw is not None:
            return await self.client.post(path, data=raw, headers=self._headers())
        return await self.client.post(path, json=body if body is not None else {}, headers=self._headers())

    async def test_unknown_session_does_not_fall_back(self):
        tree = await self._get("/api/tree?session=zzzz")
        self.assertEqual(tree.status, 404)
        payload = await tree.json()
        self.assertIn("session", payload.get("error", ""))

        action = await self._post(
            "/api/git/action?session=zzzz",
            {"action": "stage", "path": "a.py"},
        )
        self.assertEqual(action.status, 404)
        staged_a = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=self.proj_a, check=True, capture_output=True, text=True,
        ).stdout
        staged_b = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=self.proj_b, check=True, capture_output=True, text=True,
        ).stdout
        self.assertEqual(staged_a.strip(), "")
        self.assertEqual(staged_b.strip(), "")

        ws = await self._get("/ws/pty/zzzz/shell")
        self.assertEqual(ws.status, 404)

        default_tree = await self._get("/api/tree")
        self.assertEqual(default_tree.status, 200)
        default_payload = await default_tree.json()
        self.assertEqual(default_payload["path"], str(self.proj_a.resolve()))

        real_tree = await self._get(f"/api/tree?session={self.session_b}")
        self.assertEqual(real_tree.status, 200)
        real_payload = await real_tree.json()
        self.assertEqual(real_payload["path"], str(self.proj_b.resolve()))

    async def test_malformed_post_bodies_return_400(self):
        cases = [
            ("/api/persyst/add", "not json"),
            ("/api/persyst/add", "[1,2]"),
            ("/api/sessions", "not json"),
            ("/api/sessions", "[1,2]"),
            ("/api/git/action", "not json"),
            ("/api/git/action", "[1,2]"),
            ("/api/mcp/add", "not json"),
            ("/api/mcp/add", "[1,2]"),
            ("/api/agents", "not json"),
            ("/api/agents", "[1,2]"),
            ("/api/settings", "not json"),
            ("/api/settings", "[1,2]"),
            ("/api/persyst/delete", "not json"),
            ("/api/persyst/delete", "[1,2]"),
        ]
        for path, raw in cases:
            with self.subTest(path=path, raw=raw):
                resp = await self._post(path, raw=raw)
                self.assertEqual(resp.status, 400, await resp.text())
                data = await resp.json()
                self.assertTrue(data.get("error"))

        bad_importance = await self._post(
            "/api/persyst/add",
            {"content": "x", "importance": "abc"},
        )
        self.assertEqual(bad_importance.status, 400)
        body = await bad_importance.json()
        self.assertIn("importance", body.get("error", ""))

        bad_settings = await self._post("/api/settings", {"notifications_enabled": "yes"})
        self.assertEqual(bad_settings.status, 400)

        bad_delete = await self._post("/api/persyst/delete", {"id": "abc"})
        self.assertEqual(bad_delete.status, 400)

        bad_session_path = await self._post("/api/sessions", {"path": 12})
        self.assertEqual(bad_session_path.status, 400)

    def test_error_responses_are_checked_by_identity(self):
        from aiohttp import web
        from server import _json_error

        resp = _json_error("invalid JSON body")
        self.assertIsInstance(resp, web.Response)
        self.assertEqual(resp.status, 400)
        # aiohttp 3.11 makes StreamResponse falsy via __len__ == 0, so handlers
        # must not use `if err:` on response objects.
        self.assertIsNotNone(resp)
        src = (REPO / "server.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?m)^\s+if err:\s*$", src))
        self.assertIn("if err is not None:", src)
        self.assertIn('(err or out)', src)

    async def test_delete_unknown_session_returns_404(self):
        resp = await self.client.delete(
            "/api/sessions/does-not-exist",
            headers=self._headers(json_body=False),
        )
        self.assertEqual(resp.status, 404)
        data = await resp.json()
        self.assertIn("session", data.get("error", ""))
        self.assertIn(self.session_a, self.mc.sessions)
        self.assertIn(self.session_b, self.mc.sessions)

    async def test_persyst_sync_writes_ordinary_memories(self):
        rules = self.proj_a / ".agents" / "AGENTS.md"
        rules.parent.mkdir()
        rules.write_text(
            "# ScopeKeep\n\n<!-- PERSYST_CONTEXT_START -->\n<!-- PERSYST_CONTEXT_END -->\n",
            encoding="utf-8",
        )
        session = self.mc.sessions[self.session_a]
        session.persyst._cmd_spec = ("node", ["scopekeep"], "scopekeep")
        memories = [
            {"id": 1, "content": "Decision: keep the public API stable"},
            {"id": 2, "content": "Use a.py as the entry point"},
        ]

        async def fake_call(name, arguments=None, timeout=18.0):
            if name == "add_memory":
                return {"id": 2, "ok": True}
            if name in ("get_important_memories", "get_recent_memories"):
                return {"memories": memories}
            return {}

        session.persyst.call_tool = fake_call
        resp = await self._post(
            f"/api/persyst/add?session={self.session_a}",
            {"content": "Use a.py as the entry point", "importance": 0.9},
        )
        self.assertEqual(resp.status, 200, await resp.text())

        deadline = time.time() + 3.0
        text = ""
        while time.time() < deadline:
            text = rules.read_text(encoding="utf-8")
            if "Use a.py as the entry point" in text:
                break
            await asyncio.sleep(0.05)
        self.assertIn("Use a.py as the entry point", text)
        self.assertIn("Decision: keep the public API stable", text)


class PersystContextTests(unittest.TestCase):
    def test_format_includes_ordinary_memories_within_budget(self):
        memories = [
            {"content": "Use a.py as the entry point"},
            {"content": "Decision: keep the public API stable"},
            {"content": "x" * 4000},
        ]
        rendered = format_persyst_active_context(memories, budget=120)
        self.assertIn("Use a.py as the entry point", rendered)
        self.assertLessEqual(len(rendered), 120)
        self.assertNotIn("x" * 200, rendered)

    def test_write_updates_agents_md_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / ".agents" / "AGENTS.md"
            rules.parent.mkdir()
            rules.write_text(
                "keep me\n<!-- PERSYST_CONTEXT_START -->\nold\n<!-- PERSYST_CONTEXT_END -->\nfooter\n",
                encoding="utf-8",
            )
            updated = write_persyst_rules_context(tmp, "- Use a.py as the entry point")
            self.assertEqual(updated, 1)
            text = rules.read_text(encoding="utf-8")
            self.assertIn("Use a.py as the entry point", text)
            self.assertIn("keep me", text)
            self.assertIn("footer", text)
            self.assertNotIn("\nold\n", text)


class CliRegressionTests(unittest.TestCase):
    def _run(self, *args, timeout=8):
        return subprocess.run(
            [str(MC), *args],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def test_help_and_version(self):
        help_first = self._run("--help")
        self.assertEqual(help_first.returncode, 0)
        self.assertIn("Usage: mc", help_first.stdout)
        self.assertIn("--port", help_first.stdout)
        self.assertIn("--no-open", help_first.stdout)

        help_after_dir = self._run(str(REPO), "--help")
        self.assertEqual(help_after_dir.returncode, 0)
        self.assertIn("Usage: mc", help_after_dir.stdout)

        version = self._run("--version")
        self.assertEqual(version.returncode, 0)
        self.assertIn("Mission Control", version.stdout)
        self.assertNotIn("Not a directory", version.stderr)

    def test_unknown_flags_and_extra_args_are_rejected(self):
        bogus = self._run("--bogus")
        self.assertNotEqual(bogus.returncode, 0)
        self.assertIn("Unknown option", bogus.stderr)
        self.assertNotIn("Not a directory: --bogus", bogus.stderr)

        extra = self._run("doctor", "extra")
        self.assertNotEqual(extra.returncode, 0)
        self.assertTrue(extra.stderr)

        missing_dir = self._run("--web", "--no-open", "/nonexistent-mc-dir")
        self.assertNotEqual(missing_dir.returncode, 0)
        self.assertIn("Not a directory", missing_dir.stderr)

    def test_web_flags_work_before_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            proc = subprocess.Popen(
                [str(MC), "--web", "--port", str(port), "--no-open", tmp],
                cwd=str(REPO),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                deadline = time.time() + 8
                output = ""
                needle = f"127.0.0.1:{port}"
                while time.time() < deadline:
                    if proc.poll() is not None:
                        rest_out = proc.stdout.read() if proc.stdout else ""
                        rest_err = proc.stderr.read() if proc.stderr else ""
                        self.fail(f"mc --web exited early: {output}{rest_out}{rest_err}")
                    line = proc.stdout.readline() if proc.stdout else ""
                    output += line
                    if needle in output:
                        break
                    time.sleep(0.05)
                self.assertIn(needle, output)
                self.assertNotIn("Not a directory: --port", output)
                token = ""
                for part in output.split():
                    if "token=" in part:
                        token = part.split("token=", 1)[1]
                self.assertTrue(token)
                import urllib.request
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/sessions",
                    headers={"X-MC-Token": token, "Host": f"127.0.0.1:{port}"},
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

    def test_server_and_app_reject_invalid_directory(self):
        server = subprocess.run(
            [sys.executable, str(REPO / "server.py"), "--web", "--no-open", "/nonexistent-mc-dir"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=8,
        )
        self.assertNotEqual(server.returncode, 0)
        self.assertIn("Not a directory", server.stderr)
        self.assertNotIn(str(Path.home()), server.stdout)

        app = subprocess.run(
            [sys.executable, str(REPO / "app.py"), "/nonexistent-mc-dir"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            timeout=8,
        )
        self.assertNotEqual(app.returncode, 0)
        combined = app.stderr + app.stdout
        self.assertIn("Not a directory", combined)


class BackupPermissionTests(unittest.TestCase):
    def test_backup_keeps_original_mode(self):
        from server import McpHub

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            project = home / "project"
            project.mkdir()
            with mock.patch.dict(os.environ, {"HOME": str(home)}):
                hub = McpHub()
                path = home / ".gemini" / "config" / "mcp_config.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"mcpServers": {"demo": {"command": "node"}}}), encoding="utf-8")
                os.chmod(path, 0o644)
                hub.toggle_server(str(project), "demo", "agy-global")
                backup = path.with_suffix(path.suffix + ".mc.bak")
                self.assertTrue(backup.is_file())
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
                self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
