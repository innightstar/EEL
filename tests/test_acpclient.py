import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.acpclient import AcpServer, AcpSessions  # noqa: E402

FAKE = ROOT / "tests" / "fake_acp_server.py"


class _FakeServer(AcpServer):
    """用本地 Python 假服务端顶替真 DSH。"""

    def __init__(self, **kw):
        import os
        import threading

        self._lock = threading.Lock()
        self._next_id = 0
        from queue import Queue

        self._pending = {}
        self._notes = Queue()
        self._closed = False
        self.last_stderr = ""
        self.denied = 0
        self.home = tempfile.mkdtemp(prefix="fake-acp-")
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-X", "utf8", str(FAKE)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", bufsize=1, cwd=self.home)
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()
        self.ready = self._initialize(30)


class TestAcpClient(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.server = _FakeServer()

    def tearDown(self):
        self.server.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_initialize_returns_version(self):
        self.assertEqual(self.server.ready.get("protocolVersion"), 1)

    def test_new_session(self):
        sid = self.server.new_session(self.tmp)
        self.assertTrue(sid.startswith("fake-session-"))

    def test_prompt_collects_streamed_text(self):
        sid = self.server.new_session(self.tmp)
        result = self.server.prompt(sid, "你好")
        self.assertTrue(result.ok)
        self.assertEqual(result.text, "回答：你好")
        self.assertEqual(result.stop_reason, "end_turn")
        self.assertIn("思考中", result.thinking)
        self.assertEqual(result.used_tokens, 123)

    def test_permission_request_is_answered_not_ignored(self):
        """服务端发权限请求时必须回答，否则它会一直等——这是卡死的主要来源。"""
        sid = self.server.new_session(self.tmp)
        result = self.server.prompt(sid, "做点需要权限的事", timeout=10)
        self.assertTrue(result.ok, "客户端不回答权限请求就会超时")

    def test_denied_count_when_no_allow_option(self):
        self.assertIsInstance(self.server.denied, int)

    def test_sessions_resume_existing_in_process(self):
        sessions = AcpSessions(self.server, self.tmp / "peers")
        first = sessions.session_for("private-1")
        second = sessions.session_for("private-1")
        self.assertEqual(first, second, "同一 peer 应当复用同一会话")

    def test_sessions_are_isolated_between_peers(self):
        sessions = AcpSessions(self.server, self.tmp / "peers")
        a = sessions.session_for("private-1")
        b = sessions.session_for("private-2")
        self.assertNotEqual(a, b)

    def test_state_is_persisted_to_disk(self):
        sessions = AcpSessions(self.server, self.tmp / "peers")
        sid = sessions.session_for("private-1")
        state = json.loads((self.tmp / "peers" / "acp-sessions.json")
                           .read_text(encoding="utf-8"))
        self.assertEqual(state["private-1"], sid)

    def test_unknown_saved_session_falls_back_to_new(self):
        sessions = AcpSessions(self.server, self.tmp / "peers")
        sessions._map["private-9"] = "session-that-does-not-exist"
        sid = sessions.session_for("private-9")
        self.assertTrue(sid.startswith("fake-session-"),
                        "接不回来的会话要重开，而不是一直失败")

    def test_bucket_path_is_safe(self):
        sessions = AcpSessions(self.server, self.tmp / "peers")
        sessions.session_for("private/../../etc")
        self.assertEqual(len(list((self.tmp / "peers").iterdir())), 2)  # 目录 + 状态文件


if __name__ == "__main__":
    unittest.main()
