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
from eel.onebot import Bot, Incoming, OneBotClient  # noqa: E402


class _Bridge:
    def __init__(self):
        self.calls = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):                # noqa: N802
                n = int(self.headers.get("content-length") or 0)
                outer.calls.append({"path": self.path,
                                    "body": json.loads(self.rfile.read(n).decode() or "{}")})
                payload = b'{"status":"ok","retcode":0}'
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                return

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _inc(scope, peer, user=42):
    return Incoming(scope=scope, peer_id=peer, user_id=user, text="hi")


class TestAllowList(unittest.TestCase):
    def test_empty_denies_everyone(self):
        allow = AllowList()
        self.assertFalse(allow.allows(_inc("private", 42))[0])
        self.assertFalse(allow.allows(_inc("group", 900))[0])
        self.assertIn("默认全拒", allow.allows(_inc("private", 42))[1])

    def test_user_allowed_only_private(self):
        allow = AllowList(users={42})
        self.assertTrue(allow.allows(_inc("private", 42))[0])
        self.assertFalse(allow.allows(_inc("group", 42))[0],
                         "用户白名单不该放行同号的群")

    def test_group_allowed_only_group(self):
        allow = AllowList(groups={900})
        self.assertTrue(allow.allows(_inc("group", 900))[0])
        self.assertFalse(allow.allows(_inc("private", 900))[0],
                         "群放行不代表任何人能私聊 bot")

    def test_star_allows_all(self):
        allow = AllowList.from_config({"users": ["*"]})
        self.assertTrue(allow.allow_all)
        self.assertTrue(allow.allows(_inc("group", 1))[0])

    def test_bad_id_is_rejected_loudly(self):
        with self.assertRaises(ValueError) as ctx:
            AllowList.from_config({"users": ["abc"]})
        self.assertIn("非法 id", str(ctx.exception))

    def test_from_file(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "allow.json"
            path.write_text(json.dumps({"users": [7], "groups": [8]}),
                            encoding="utf-8")
            allow = AllowList.from_file(path)
            self.assertEqual(allow.users, {7})
            self.assertEqual(allow.groups, {8})
            self.assertIn("allow.json", allow.source)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_describe_is_honest_about_empty(self):
        self.assertIn("全拒", AllowList().describe())


class TestBotWhitelist(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bridge = _Bridge()
        self.sessions = []

        def session_for(incoming):
            self.sessions.append(incoming.peer_id)

            class S:
                def say(self, text):
                    return {"reply": "ok"}
            return S()

        self.session_for = session_for

    def _bot(self, allow: AllowList):
        return Bot(OneBotClient(self.bridge.url), self.session_for,
                   allowlist=allow)

    def tearDown(self):
        self.bridge.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _event(self, scope="private", peer=42, mid=1):
        ev = {"post_type": "message", "message_type": scope, "self_id": 1,
              "user_id": 42, "message_id": mid, "raw_message": "hi"}
        if scope == "group":
            ev["group_id"] = peer
        else:
            ev["user_id"] = peer
        return ev

    def test_denied_user_gets_no_reply_and_no_session(self):
        bot = self._bot(AllowList(users={999}))
        out = bot.handle(self._event())
        self.assertEqual(out["skipped"], "not allowed")
        self.assertEqual(self.sessions, [], "被拒的消息不该建会话")
        self.assertEqual(self.bridge.calls, [], "被拒时不该往桥上发东西")
        self.assertEqual(bot.denied, 1)

    def test_allowed_user_gets_reply(self):
        bot = self._bot(AllowList(users={42}))
        out = bot.handle(self._event())
        self.assertTrue(out["ok"])
        self.assertEqual(bot.handled, 1)
        self.assertEqual(self.sessions, [42])

    def test_group_needs_group_whitelist(self):
        bot = self._bot(AllowList(users={42}))
        out = bot.handle(self._event(scope="group", peer=900))
        self.assertEqual(out["skipped"], "not allowed")

    def test_denied_does_not_consume_message_id(self):
        bot = self._bot(AllowList(users={999}))
        bot.handle(self._event(mid=5))
        bot.allowlist = AllowList(users={42})
        out = bot.handle(self._event(mid=5))
        self.assertTrue(out["ok"], "被拒的消息不该进 seen，否则放行后同 id 会被当重复")

    def test_notify_denied_sends_one_line(self):
        bot = self._bot(AllowList(users={999}))
        bot.notify_denied = True
        bot.handle(self._event())
        self.assertEqual(self.bridge.calls[-1]["body"]["message"], "（未授权）")

    def test_stats_reports_denials(self):
        bot = self._bot(AllowList())
        bot.handle(self._event())
        self.assertEqual(bot.stats()["denied"], 1)


if __name__ == "__main__":
    unittest.main()
