"""Unit tests for Mission Control's pure/backend helpers.

Run with:  python3 -m unittest discover -s tests -v
"""

import json
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from server import McpHub, PtyProcess, TokenTracker, _strip_jsonc, build_tree  # noqa: E402


class JsoncTests(unittest.TestCase):
    def test_comments_are_removed(self):
        raw = '{\n // line\n "a": 1, /* block */ "b": 2\n}'
        self.assertEqual(json.loads(_strip_jsonc(raw)), {"a": 1, "b": 2})

    def test_trailing_commas_are_removed(self):
        raw = '{"a": [1, 2,], "b": {"c": 3,},}'
        self.assertEqual(json.loads(_strip_jsonc(raw)), {"a": [1, 2], "b": {"c": 3}})

    def test_commas_inside_strings_are_preserved(self):
        raw = '{"x": "a,}", "y": "b,]", "z": "// not a comment"}'
        self.assertEqual(
            json.loads(_strip_jsonc(raw)),
            {"x": "a,}", "y": "b,]", "z": "// not a comment"},
        )


class TreeTests(unittest.TestCase):
    def test_truncation_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(12):
                Path(tmp, f"f{i}.txt").write_text("x")
            tree, truncated = build_tree(tmp, {}, max_entries=5)
            self.assertTrue(truncated)
            self.assertLessEqual(len(tree), 5)

    def test_small_tree_is_not_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.txt").write_text("x")
            Path(tmp, "sub").mkdir()
            Path(tmp, "sub", "b.txt").write_text("x")
            tree, truncated = build_tree(tmp, {"a.txt": "M"})
            self.assertFalse(truncated)
            self.assertEqual(tree[0]["name"], "sub")
            self.assertEqual(tree[1]["status"], "M")


class TokenTrackerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.project = self.root / "proj"
        self.project.mkdir()
        self.db = self.root / "opencode.db"
        self.tracker = TokenTracker()

    def tearDown(self):
        self._tmp.cleanup()

    def _msg(self, session_id, seq, ts_ms, t_in=0, t_out=0, t_reas=0, t_cr=0, t_cw=0, model="deepseek"):
        payload = {
            "modelID": model,
            "cost": 0.0,
            "tokens": {
                "input": t_in, "output": t_out, "reasoning": t_reas,
                "cache": {"read": t_cr, "write": t_cw},
            },
        }
        return (
            f"msg_{seq}", session_id, "assistant", seq, ts_ms,
            json.dumps(payload),
        )

    def _make_v2(self):
        conn = sqlite3.connect(self.db)
        conn.execute(
            "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, title TEXT, directory TEXT, "
            "model TEXT, cost TEXT, tokens_input TEXT, tokens_output TEXT, "
            "tokens_reasoning TEXT, tokens_cache_read TEXT, tokens_cache_write TEXT, "
            "time_created INTEGER, time_updated INTEGER)"
        )
        conn.execute(
            "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, "
            "seq INTEGER, time_created INTEGER, data TEXT)"
        )
        now_ms = int(time.time() * 1000)
        conn.execute(
            "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "ses_test", "MC session", str(self.project),
                json.dumps({"id": "deepseek-v4.1-flash-free", "providerID": "opencode"}),
                "0.0003", "1500", "300", "50", "9000", "0",
                now_ms - 60_000, now_ms - 15_000,
            ),
        )
        rows = [
            self._msg("ses_test", 1, now_ms - 50_000, t_in=100, t_out=10, t_reas=5, t_cr=50),
            self._msg("ses_test", 2, now_ms - 40_000, t_in=0, t_out=0),  # skipped
            self._msg("ses_test", 3, now_ms - 15_000, t_in=200, t_out=20, t_reas=7, t_cr=80),
            self._msg("ses_test", 4, now_ms - 3 * 86400_000, t_in=300, t_out=30, t_reas=9, t_cr=70),
        ]
        conn.executemany("INSERT INTO session_message VALUES (?,?,?,?,?,?)", rows)
        conn.commit()
        conn.close()

    def test_opencode_v2_sqlite_is_read(self):
        self._make_v2()
        oc = self.tracker._scan_opencode_sqlite(self.db, str(self.project))
        self.assertIsNotNone(oc)
        self.assertTrue(oc["available"])
        self.assertEqual(oc["input"], 1500)
        self.assertEqual(oc["cache_read"], 9000)
        self.assertEqual(oc["output"], 300 + 50)
        self.assertEqual(oc["total"], 1500 + 9000 + 350)
        self.assertEqual(oc["turns"], 3)
        # Only the two recent messages count toward the 24h window.
        self.assertEqual(oc["today_total"], 165 + 307)
        self.assertEqual(oc["active_model"], "deepseek-v4.1-flash-free")
        self.assertEqual(oc["active_ctx"], 280)
        self.assertEqual(oc["active_total"], 1500 + 300 + 50 + 9000)
        self.assertTrue(oc["sessions"][0]["workspace_match"])
        self.assertEqual(oc["sessions"][0]["turns"], 3)
        self.assertEqual([h["step"] for h in oc["turn_history"]], [1, 2, 3])

    def test_opencode_legacy_sqlite_still_works(self):
        conn = sqlite3.connect(self.db)
        conn.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT, directory TEXT, "
            "time_created INTEGER, time_updated INTEGER)"
        )
        conn.execute(
            "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT)"
        )
        now_ms = int(time.time() * 1000)
        conn.execute(
            "INSERT INTO session VALUES (?,?,?,?,?)",
            ("ses_old", "Legacy", str(self.project), now_ms - 10_000, now_ms),
        )
        conn.execute(
            "INSERT INTO message VALUES (?,?,?,?)",
            (
                "msg_old", "ses_old", now_ms - 5000,
                json.dumps({
                    "modelID": "deepseek", "cost": 0.0,
                    "tokens": {"input": 10, "output": 1, "reasoning": 0, "cache": {"read": 5, "write": 0}},
                }),
            ),
        )
        conn.commit()
        conn.close()
        oc = self.tracker._scan_opencode_sqlite(self.db, str(self.project))
        self.assertTrue(oc["available"])
        self.assertEqual(oc["turns"], 1)
        self.assertEqual(oc["input"], 10)
        self.assertEqual(oc["cache_read"], 5)
        self.assertEqual(oc["active_model"], "deepseek")


class McpHubTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.project = self.home / "project"
        self.project.mkdir()
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        self.env.start()
        self.hub = McpHub()

    def tearDown(self):
        self.env.stop()
        self._tmp.cleanup()

    def _agy_config(self):
        return self.home / ".gemini" / "config" / "mcp_config.json"

    def _write_agy(self, payload: str, mode: int = 0o600):
        path = self._agy_config()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload)
        os.chmod(path, mode)
        return path

    def test_agy_toggle_uses_native_disabled_flag(self):
        path = self._write_agy(json.dumps({"mcpServers": {"demo": {"type": "stdio", "command": "node", "args": ["x"]}}}))
        self.assertFalse(self.hub.toggle_server(str(self.project), "demo", "agy-global"))
        data = json.loads(path.read_text())
        self.assertTrue(data["mcpServers"]["demo"]["disabled"])
        self.assertTrue(self.hub.toggle_server(str(self.project), "demo", "agy-global"))
        self.assertFalse(json.loads(path.read_text())["mcpServers"]["demo"]["disabled"])

    def test_save_preserves_permissions_and_makes_backup(self):
        path = self._write_agy(json.dumps({"mcpServers": {"demo": {"command": "node"}}}), mode=0o640)
        self.hub.toggle_server(str(self.project), "demo", "agy-global")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        backup = path.with_suffix(path.suffix + ".mc.bak")
        self.assertTrue(backup.is_file())
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)

    def test_invalid_config_is_not_overwritten(self):
        path = self._write_agy("{ this is not json")
        with self.assertRaises(ValueError):
            self.hub.toggle_server(str(self.project), "demo", "agy-global")
        with self.assertRaises(ValueError):
            self.hub.add_server(str(self.project), "demo", "agy-global", "stdio", "node", ["x"], "", {})
        self.assertEqual(path.read_text(), "{ this is not json")

    def test_project_config_keeps_portable_shape(self):
        self.hub.add_server(
            str(self.project), "remote", "project-mcp", "http", "", [], "https://example.com/mcp", {}
        )
        entry = json.loads((self.project / ".mcp.json").read_text())["mcpServers"]["remote"]
        self.assertEqual(entry, {"url": "https://example.com/mcp"})
        self.assertFalse(self.hub.toggle_server(str(self.project), "remote", "project-mcp"))
        data = json.loads((self.project / ".mcp.json").read_text())
        self.assertNotIn("remote", data["mcpServers"])
        self.assertIn("remote", data["_disabledMcpServers"])
        self.assertTrue(self.hub.toggle_server(str(self.project), "remote", "project-mcp"))
        self.assertIn("remote", json.loads((self.project / ".mcp.json").read_text())["mcpServers"])

    def test_http_add_writes_native_server_url(self):
        self.hub.add_server(
            str(self.project), "remote", "agy-global", "http", "", [], "https://example.com/mcp", {}
        )
        entry = json.loads(self._agy_config().read_text())["mcpServers"]["remote"]
        self.assertEqual(entry, {"serverUrl": "https://example.com/mcp", "disabled": False})

    def test_opencode_toggle_uses_enabled_flag(self):
        path = self.home / ".config" / "opencode" / "opencode.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"mcp": {"fs": {"type": "local", "command": ["npx", "x"], "enabled": True}}}))
        self.assertFalse(self.hub.toggle_server(str(self.project), "fs", "opencode-global"))
        self.assertFalse(json.loads(path.read_text())["mcp"]["fs"]["enabled"])

    def test_opencode_v2_servers_map(self):
        path = self.home / ".config" / "opencode" / "opencode.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "mcp": {
                "timeout": {"startup": 60000},
                "servers": {"fs": {"type": "local", "command": ["npx", "x"]}},
            }
        }))
        servers = self.hub.list_all(str(self.project))["servers"]
        names = {s["name"] for s in servers if s["source_id"] == "opencode-global"}
        self.assertEqual(names, {"fs"})
        self.assertFalse(self.hub.toggle_server(str(self.project), "fs", "opencode-global"))
        data = json.loads(path.read_text())
        entry = data["mcp"]["servers"]["fs"]
        self.assertTrue(entry["disabled"])
        self.assertNotIn("enabled", entry)
        self.assertEqual(data["mcp"]["timeout"], {"startup": 60000})
        self.assertTrue(self.hub.toggle_server(str(self.project), "fs", "opencode-global"))
        self.assertFalse(json.loads(path.read_text())["mcp"]["servers"]["fs"]["disabled"])

    def test_opencode_legacy_written_enabled_is_healed_on_toggle(self):
        path = self.home / ".config" / "opencode" / "opencode.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "mcp": {"servers": {"fs": {"type": "local", "command": ["npx", "x"], "enabled": False}}}
        }))
        self.assertTrue(self.hub.toggle_server(str(self.project), "fs", "opencode-global"))
        entry = json.loads(path.read_text())["mcp"]["servers"]["fs"]
        self.assertFalse(entry["disabled"])
        self.assertNotIn("enabled", entry)

    def test_opencode_v2_add_omits_enabled_flag(self):
        self.hub.add_server(
            str(self.project), "fs", "opencode-global", "stdio", "npx", ["x"], "", {}
        )
        path = self.home / ".config" / "opencode" / "opencode.json"
        entry = json.loads(path.read_text())["mcp"]["servers"]["fs"]
        self.assertEqual(entry, {"type": "local", "command": ["npx", "x"]})
        self.assertEqual(self.hub.list_all(str(self.project))["summary"]["opencode_count"], 1)

    def test_sync_preserves_disabled_state(self):
        self.hub.add_server(
            str(self.project), "fs", "agy-global", "stdio", "npx", ["x"], "", {}
        )
        self.hub.toggle_server(str(self.project), "fs", "agy-global")
        self.hub.sync_server(str(self.project), "fs", "agy-global", "opencode-global")
        servers = self.hub.list_all(str(self.project))["servers"]
        synced = [s for s in servers if s["name"] == "fs" and s["source_id"] == "opencode-global"]
        self.assertEqual(len(synced), 1)
        self.assertFalse(synced[0]["enabled"])


class PtyResizeTests(unittest.TestCase):
    class _Loop:
        def __init__(self):
            self.calls = []

        def call_later(self, delay, cb):
            self.calls.append((delay, cb))
            return None

    def _proc(self):
        p = PtyProcess("opencode", "/tmp")
        p.master_fd = 99
        p.pid = 4242
        p._loop = self._Loop()
        return p

    def test_resize_is_deduplicated(self):
        p = self._proc()
        with mock.patch("server.fcntl.ioctl") as ioctl, \
             mock.patch("server.os.getpgid", return_value=4242), \
             mock.patch("server.os.killpg") as kill:
            p.resize(120, 40)
            p.resize(120, 40)
            self.assertEqual(ioctl.call_count, 1)
            self.assertEqual(kill.call_count, 1)
            self.assertEqual((p.cols, p.rows), (120, 40))
            p.resize(121, 40)
            self.assertEqual(ioctl.call_count, 2)

    def test_nudge_restores_size_when_undisturbed(self):
        p = self._proc()
        p.cols, p.rows = 120, 40
        with mock.patch("server.fcntl.ioctl") as ioctl, \
             mock.patch("server.os.getpgid", return_value=4242), \
             mock.patch("server.os.killpg") as kill:
            p.nudge_repaint()
            self.assertEqual((p.cols, p.rows), (119, 40))
            self.assertEqual(len(p._loop.calls), 1)
            delay, restore = p._loop.calls[0]
            self.assertAlmostEqual(delay, 0.09)
            restore()
            self.assertEqual((p.cols, p.rows), (120, 40))
            self.assertEqual(ioctl.call_count, 2)
            self.assertEqual(kill.call_count, 2)

    def test_client_resize_wins_over_pending_nudge(self):
        p = self._proc()
        p.cols, p.rows = 120, 40
        with mock.patch("server.fcntl.ioctl") as ioctl, \
             mock.patch("server.os.getpgid", return_value=4242), \
             mock.patch("server.os.killpg"):
            p.nudge_repaint()
            p.resize(130, 45)
            _, restore = p._loop.calls[0]
            restore()
            self.assertEqual((p.cols, p.rows), (130, 45))
            self.assertEqual(ioctl.call_count, 2)

    def test_dec_private_mode_tracking_and_restore(self):
        p = self._proc()
        self.assertFalse(p.in_alt_screen)
        # Split escape sequence across two chunks to simulate partial os.read()
        p._update_dec_modes(b"\x1b[?1049h\x1b[?1000;10")
        p._update_dec_modes(b"06h\x1b[?2004h\x1b[?25l")
        self.assertTrue(p.in_alt_screen)
        seq = p.mode_restore_sequence()
        self.assertIn("\x1b[?1049h", seq)
        self.assertIn("\x1b[?1000h", seq)
        self.assertIn("\x1b[?1006h", seq)
        self.assertIn("\x1b[?2004h", seq)
        self.assertIn("\x1b[?25l", seq)
        # Exiting alt screen disables in_alt_screen cleanly
        p._update_dec_modes(b"\x1b[?1049l\x1b[?1000l\x1b[?25h")
        self.assertFalse(p.in_alt_screen)
        self.assertNotIn("\x1b[?1049h", p.mode_restore_sequence())
        self.assertNotIn("\x1b[?1000h", p.mode_restore_sequence())
        self.assertNotIn("\x1b[?25l", p.mode_restore_sequence())

    def test_incremental_utf8_and_truncated_replay_skip_continuation_bytes(self):
        p = self._proc()
        box = "╭─╮".encode("utf-8")  # 9 bytes (3 bytes per glyph)
        # Split right in the middle of the first 3-byte box-drawing character
        out1 = p._utf8_decoder.decode(box[:2], final=False)
        out2 = p._utf8_decoder.decode(box[2:], final=False)
        self.assertEqual(out1 + out2, "╭─╮")
        self.assertNotIn("\ufffd", out1 + out2)

        # Truncated buffer starting with stray UTF-8 continuation bytes should not emit U+FFFD
        p.buffer = bytearray(box[1:])
        p._buffer_truncated = True
        replayed = p.replay_text()
        self.assertEqual(replayed, "─╮")
        self.assertNotIn("\ufffd", replayed)

    def test_restart_forces_close_and_respawns_running_pty(self):
        p = self._proc()
        p.started = True
        p.exited = False
        called = {}

        def fake_start(loop, force=False):
            called["loop"] = loop
            called["force"] = force

        with mock.patch.object(p, "start", side_effect=fake_start):
            p.restart(p._loop, cols=132, rows=42)
        self.assertTrue(called.get("force"))
        self.assertEqual((p.cols, p.rows), (132, 42))

    def test_custom_agent_pty_command_and_state_store_crud(self):
        from harness import StateStore

        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            rec = store.add_agent("Codex", "codex --full-auto", agent_id="codex", color="#4ade80")
            self.assertEqual(rec["id"], "codex")
            self.assertEqual(rec["command"], "codex --full-auto")
            self.assertEqual(len(store.get_agents()), 1)

            # Duplicate and built-in IDs are rejected
            with self.assertRaises(ValueError):
                store.add_agent("Codex 2", "codex", agent_id="codex")
            with self.assertRaises(ValueError):
                store.add_agent("OpenCode", "opencode", agent_id="opencode")

            # Custom agent PTY builds command with detected shell (falls back to bash if zsh missing)
            p = PtyProcess("codex", tmp, command=rec["command"], label=rec["label"])
            with mock.patch("server.shutil.which", side_effect=lambda b: "/usr/bin/bash" if b == "bash" else None):
                cmd = p._build_command()
            self.assertEqual(cmd, ["/usr/bin/bash", "-ic", "clear; codex --full-auto; exec /usr/bin/bash"])

            self.assertTrue(store.delete_agent("codex"))
            self.assertEqual(store.get_agents(), [])

    def test_project_session_initializes_harness_loop_and_serializes(self):
        from server import ProjectSession

        with tempfile.TemporaryDirectory() as tmp:
            s = ProjectSession(
                tmp,
                custom_agents=[{"id": "codex", "label": "Codex", "command": "codex", "color": "#4ade80"}],
            )
            try:
                self.assertIsNotNone(s.harness_loop)
                self.assertIn("codex", s.ptys)
                d = s.to_dict()
                self.assertEqual(d["path"], os.path.abspath(tmp))
                self.assertIn("codex", d["agents"])
                self.assertEqual(d["loop_state"], "idle")
                s.remove_custom_agent("codex")
                self.assertNotIn("codex", s.ptys)
                self.assertIsNotNone(s.harness_loop)
            finally:
                s.close()

    def test_arm_mobile_telemetry_normalization(self):
        from server import SystemTelemetry

        self.assertEqual(SystemTelemetry._normalize_temp_c(42500), 42.5)
        self.assertEqual(SystemTelemetry._normalize_temp_c(385), 38.5)
        self.assertEqual(SystemTelemetry._normalize_temp_c(44), 44.0)
        self.assertIsNone(SystemTelemetry._normalize_temp_c(-1000))


if __name__ == "__main__":
    unittest.main()
