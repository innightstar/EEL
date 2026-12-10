import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.dshbridge import (  # noqa: E402
    DshBackedChat,
    DshRunner,
    PeerSessions,
    parse_events,
)


class TestParseEvents(unittest.TestCase):
    def test_opening_session_and_final(self):
        stdout = "\n".join([
            json.dumps({"type": "session", "sessionId": "session-abc"}),
            json.dumps({"type": "text", "text": "中间话"}),
            json.dumps({"type": "final", "sessionId": "session-abc",
                        "text": "最终答案", "reason": {"kind": "completed"}}),
        ])
        events, sid, text, reason = parse_events(stdout)
        self.assertEqual(sid, "session-abc")
        self.assertEqual(text, "最终答案")
        self.assertEqual(reason, "completed")
        self.assertEqual(len(events), 3)

    def test_non_json_lines_are_ignored(self):
        stdout = "dsh: warning\n" + json.dumps({"type": "final", "text": "x"})
        _, _, text, _ = parse_events(stdout)
        self.assertEqual(text, "x")

    def test_missing_final_gives_empty_text(self):
        stdout = json.dumps({"type": "session", "sessionId": "s1"})
        _, sid, text, reason = parse_events(stdout)
        self.assertEqual((sid, text, reason), ("s1", "", ""))

    def test_truncated_line_does_not_raise(self):
        stdout = '{"type": "final", "text": "半'
        events, _, text, _ = parse_events(stdout)
        self.assertEqual((events, text), ([], ""))


class _FakeRunner(DshRunner):
    """用一段假 NDJSON 代替真 CLI，验证桥的逻辑而不是 CLI 的行为。"""

    def __init__(self, replies, **kw):
        super().__init__(**kw)
        self.replies = list(replies)
        self.calls = []

    def run(self, task, *, cwd, session_id=""):
        from eel.dshbridge import DshResult

        self.calls.append({"task": task, "cwd": str(cwd),
                           "session_id": session_id})
        spec = self.replies.pop(0) if self.replies else {}
        if isinstance(spec, DshResult):
            return spec
        sid = spec.get("session_id") or session_id or "session-new"
        return DshResult(ok=spec.get("ok", True), reply=spec.get("reply", ""),
                         session_id=sid, reason=spec.get("reason", "completed"),
                         seconds=0.1)


class TestPeerSessions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_first_call_persists_session_id(self):
        runner = _FakeRunner([{"session_id": "session-1", "reply": "记下"}])
        peers = PeerSessions(self.tmp, runner)
        first = peers.ask("private-42", "第一句")
        self.assertEqual(first.session_id, "session-1")
        self.assertEqual(peers.state("private-42")["session_id"], "session-1")

    def test_second_call_reuses_session_id(self):
        runner = _FakeRunner([{"session_id": "session-1", "reply": "记下"},
                              {"reply": "42"}])
        peers = PeerSessions(self.tmp, runner)
        peers.ask("private-42", "第一句")
        peers.ask("private-42", "第二句")
        self.assertEqual(runner.calls[1]["session_id"], "session-1")

    def test_same_peer_keeps_same_cwd(self):
        """DSH 采纳会话要求 cwd 一致——cwd 变了续接就会失败。"""
        runner = _FakeRunner([{"session_id": "s"}, {"reply": "x"}])
        peers = PeerSessions(self.tmp, runner)
        peers.ask("private-42", "a")
        peers.ask("private-42", "b")
        self.assertEqual(runner.calls[0]["cwd"], runner.calls[1]["cwd"])

    def test_different_peers_get_different_cwd_and_session(self):
        runner = _FakeRunner([{"session_id": "s-a"}, {"session_id": "s-b"}])
        peers = PeerSessions(self.tmp, runner)
        peers.ask("private-1", "a")
        peers.ask("private-2", "b")
        self.assertNotEqual(runner.calls[0]["cwd"], runner.calls[1]["cwd"])
        self.assertNotEqual(peers.state("private-1")["session_id"],
                            peers.state("private-2")["session_id"])

    def test_failed_run_does_not_corrupt_state(self):
        from eel.dshbridge import DshResult

        runner = _FakeRunner([{"session_id": "session-good"},
                              DshResult(ok=False, reply="", session_id="",
                                        reason="超时")])
        peers = PeerSessions(self.tmp, runner)
        peers.ask("private-42", "好的那句")
        peers.ask("private-42", "坏的那句")
        self.assertEqual(peers.state("private-42")["session_id"], "session-good")

    def test_bucket_names_are_filesystem_safe(self):
        runner = _FakeRunner([{"session_id": "s"}])
        peers = PeerSessions(self.tmp, runner)
        peers.ask("group/../../etc", "x")
        children = [p.name for p in self.tmp.iterdir()]
        self.assertEqual(len(children), 1)
        self.assertNotIn("..", children[0])


class TestDshBackedChat(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_reply_and_record(self):
        from eel.workspace import Workspace

        runner = _FakeRunner([{"session_id": "s1", "reply": "嗯"}])
        chat = DshBackedChat("private-1", PeerSessions(self.tmp / "p", runner),
                             Workspace(self.tmp / "cold"))
        out = chat.say("你好")
        self.assertEqual(out["reply"], "嗯")
        self.assertTrue(out["ok"])
        self.assertTrue(list((self.tmp / "cold").rglob("exchange*")) or
                        (self.tmp / "cold" / "artifacts").exists())

    def test_failed_run_produces_a_reply_not_silence(self):
        from eel.dshbridge import DshResult

        runner = _FakeRunner([DshResult(ok=False, reply="", reason="超时")])
        chat = DshBackedChat("p", PeerSessions(self.tmp / "p", runner))
        out = chat.say("x")
        self.assertFalse(out["ok"])
        self.assertIn("超时", out["reply"])

    def test_command_has_no_session_flag_on_first_turn(self):
        runner = DshRunner(profile="headless")
        cmd = runner.build_command("hi")
        self.assertNotIn("--session-id", cmd)
        self.assertIn("--json", cmd)
        self.assertEqual(cmd[-1], "hi")

    def test_command_includes_session_on_resume(self):
        runner = DshRunner()
        cmd = runner.build_command("hi", "session-abc")
        self.assertIn("--session-id", cmd)
        self.assertIn("session-abc", cmd)


if __name__ == "__main__":
    unittest.main()
