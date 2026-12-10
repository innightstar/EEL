import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.chat import ChatSession  # noqa: E402
from eel.chatmem import FileHot, MemoryConfig  # noqa: E402
from eel.onebot import Bot, Incoming, OneBotClient, parse_event  # noqa: E402
from eel.workspace import Workspace  # noqa: E402


class _FakeBridge:
    """假 OneBot 桥：记录收到的请求，返回固定成功。"""

    def __init__(self):
        self.calls = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):                      # noqa: N802
                n = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(n).decode() or "{}")
                outer.calls.append({"path": self.path, "body": body,
                                    "auth": self.headers.get("authorization")})
                payload = json.dumps({"status": "ok", "retcode": 0,
                                      "data": {"message_id": 1}}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                return

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestParse(unittest.TestCase):
    def test_private_message(self):
        ev = {"post_type": "message", "message_type": "private", "user_id": 42,
              "self_id": 1, "raw_message": "你好", "message_id": 7}
        m = parse_event(ev)
        self.assertEqual((m.scope, m.peer_id, m.text), ("private", 42, "你好"))

    def test_group_message_uses_group_id_as_peer(self):
        ev = {"post_type": "message", "message_type": "group", "group_id": 900,
              "user_id": 42, "raw_message": "hi", "message_id": 8}
        m = parse_event(ev)
        self.assertEqual((m.scope, m.peer_id), ("group", 900))

    def test_array_message_is_flattened(self):
        ev = {"post_type": "message", "message_type": "private", "user_id": 1,
              "message": [{"type": "text", "data": {"text": "前"}},
                          {"type": "image", "data": {"file": "x"}},
                          {"type": "text", "data": {"text": "后"}}]}
        self.assertEqual(parse_event(ev).text, "前后")

    def test_heartbeat_is_ignored(self):
        self.assertIsNone(parse_event({"post_type": "meta_event"}))

    def test_self_message_detected(self):
        ev = {"post_type": "message", "message_type": "private", "user_id": 5,
              "self_id": 5, "raw_message": "x"}
        self.assertTrue(parse_event(ev).is_self)


class TestClient(unittest.TestCase):
    def setUp(self):
        self.bridge = _FakeBridge()
        self.client = OneBotClient(base_url=f"http://127.0.0.1:{self.bridge.port}",
                                   token="t0ken")

    def tearDown(self):
        self.bridge.close()

    def test_private_send_payload(self):
        inc = Incoming(scope="private", peer_id=42, user_id=42, text="hi")
        self.client.send(inc, "回复")
        call = self.bridge.calls[-1]
        self.assertTrue(call["path"].endswith("/send_private_msg"))
        self.assertEqual(call["body"], {"user_id": 42, "message": "回复"})
        self.assertEqual(call["auth"], "Bearer t0ken")

    def test_group_send_payload(self):
        inc = Incoming(scope="group", peer_id=900, user_id=42, text="hi")
        self.client.send(inc, "群回复")
        call = self.bridge.calls[-1]
        self.assertTrue(call["path"].endswith("/send_group_msg"))
        self.assertEqual(call["body"]["group_id"], 900)

    def test_unreachable_bridge_raises_with_url(self):
        client = OneBotClient(base_url="http://127.0.0.1:1")
        with self.assertRaises(RuntimeError) as ctx:
            client.login_info()
        self.assertIn("连不上", str(ctx.exception))


class TestBot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bridge = _FakeBridge()
        outer = self
        self.sessions = {}

        def session_for(incoming):
            key = (incoming.scope, incoming.peer_id)
            if key not in outer.sessions:
                cold = Workspace(self.tmp / f"cold-{key[0]}-{key[1]}")
                hot = FileHot(self.tmp / f"hot-{key[0]}-{key[1]}.jsonl")
                outer.sessions[key] = ChatSession(
                    f"{key[0]}-{key[1]}", cold, hot,
                    lambda prompt: f"回：{prompt.splitlines()[-1][:20]}",
                    MemoryConfig(keep_recent_turns=2))
            return outer.sessions[key]

        # 这一组测的是消息处理，不是鉴权；显式全放行，
        # 免得白名单默认"全拒"把它们全挡掉（那是另一组测试的事）
        self.bot = Bot(OneBotClient(f"http://127.0.0.1:{self.bridge.port}"),
                       session_for,
                       allowlist=AllowList.from_config({"users": ["*"]}))

    def tearDown(self):
        self.bridge.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _event(self, **kw):
        base = {"post_type": "message", "message_type": "private",
                "user_id": 42, "self_id": 1, "raw_message": "你好",
                "message_id": 1}
        base.update(kw)
        return base

    def test_message_gets_reply(self):
        out = self.bot.handle(self._event())
        self.assertTrue(out["ok"])
        self.assertIn("回：", out["reply"])
        self.assertTrue(self.bridge.calls[-1]["path"].endswith("/send_private_msg"))

    def test_duplicate_message_id_is_skipped(self):
        self.bot.handle(self._event())
        out = self.bot.handle(self._event())
        self.assertEqual(out["skipped"], "duplicate")
        self.assertEqual(self.bot.handled, 1)

    def test_self_message_is_skipped(self):
        out = self.bot.handle(self._event(user_id=1, self_id=1))
        self.assertEqual(out["skipped"], "self message")

    def test_heartbeat_skipped(self):
        self.assertEqual(self.bot.handle({"post_type": "meta_event"})["skipped"],
                         "not a message event")

    def test_same_peer_reuses_session(self):
        self.bot.handle(self._event(message_id=1))
        self.bot.handle(self._event(message_id=2))
        self.assertEqual(len(self.sessions), 1, "同一 peer 应复用同一会话")
        self.assertEqual(len(self.sessions[("private", 42)].memory.turns), 4)

    def test_send_failure_is_recorded_not_swallowed(self):
        self.bot.client = OneBotClient("http://127.0.0.1:1")
        out = self.bot.handle(self._event())
        self.assertFalse(out["ok"])
        self.assertTrue(self.bot.errors)

    def test_session_error_does_not_block_reply(self):
        def boom(prompt):
            raise RuntimeError("模型挂了")

        cold = Workspace(self.tmp / "cold-x")
        hot = FileHot(self.tmp / "hot-x.jsonl")
        self.bot.session_for = lambda inc: ChatSession("x", cold, hot, boom)
        out = self.bot.handle(self._event())
        self.assertTrue(out["ok"], "会话崩了也要回一句，不能让 QQ 那边干等")
        self.assertIn("内部错误", out["reply"])


if __name__ == "__main__":
    unittest.main()
