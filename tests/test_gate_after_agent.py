import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.gate import Decision  # noqa: E402
from eel.onebot import Bot  # noqa: E402


class FakeGate:
    def __init__(self, respond=True):
        self.history = []
        self.respond = respond
        self.bot_name = "鲸鱼娘"
        self.decisions = 0
        self.seen_incoming = []

    def remember(self, line):
        self.history.append(line)

    def recent_context(self, limit=12, exclude_last=True):
        lines = self.history[:-1] if exclude_last and self.history else self.history
        return list(lines[-limit:])

    def decide(self, incoming):
        self.decisions += 1
        self.seen_incoming.append(incoming)
        return Decision(self.respond, "semantic", "测试判定",
                        role="answer" if self.respond else "",
                        confidence=0.9)


class FakeClient:
    def __init__(self):
        self.sent = []

    def send(self, incoming, text):
        self.sent.append((incoming, text))
        return True


class FakeSession:
    def __init__(self, reply="我接一句"):
        self.reply = reply
        self.calls = []

    def say(self, incoming):
        self.calls.append(incoming)
        return {"reply": self.reply, "ok": True}


class TestGateAfterAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.gate = FakeGate(respond=True)
        self.client = FakeClient()
        self.session = FakeSession()
        self.bot = Bot(
            self.client, lambda incoming: self.session,
            allowlist=AllowList(groups={900}),
            gate=self.gate,
            gate_log=self.tmp / "group-decisions.jsonl",
            send_mode="always",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _event(self, text="群里有人说话", mid=1, user=42):
        return {"post_type": "message", "message_type": "group",
                "group_id": 900, "user_id": user, "self_id": 1,
                "raw_message": text, "message_id": mid,
                "sender": {"nickname": "甲"}}

    def test_gate_disagreement_is_only_a_label(self):
        """门控判不回时：Agent 仍被调用，且 Agent 选择回复时以 Agent 为准。"""
        self.gate.respond = False
        out = self.bot.handle(self._event())
        self.assertEqual(len(self.session.calls), 1,
                         "门控判不回的群消息也必须投给 Agent（否则学不会）")
        self.assertNotIn("skipped", out)
        self.assertEqual(len(self.client.sent), 1,
                         "Agent 选择回复时，门控只是标签，不能 veto")
        self.assertEqual(self.gate.decisions, 1, "门控在 Agent 之后才判")

    def test_agent_no_reply_marker_is_honored(self):
        self.session.reply = "[[不回]]"
        out = self.bot.handle(self._event())
        self.assertEqual(out["skipped"], "no-reply")
        self.assertEqual(out["agent_choice"], "no-reply")
        self.assertEqual(self.client.sent, [], "标记了不回就不该发送")

    def test_agent_no_reply_marker_with_wording_still_skips(self):
        self.session.reply = "我不接。[[不回]]"
        out = self.bot.handle(self._event())
        self.assertEqual(out["skipped"], "no-reply")
        self.assertEqual(self.client.sent, [])

    def test_both_agree_reply_is_sent(self):
        out = self.bot.handle(self._event())
        self.assertNotIn("skipped", out)
        self.assertEqual(len(self.client.sent), 1)

    def test_context_is_provided_to_agent(self):
        self.bot.handle(self._event("第一句", mid=1))
        self.bot.handle(self._event("第二句", mid=2))
        incoming = self.session.calls[-1]
        self.assertTrue(any("第一句" in line for line in incoming.context),
                        "Agent 应当收到上下文（不含当前这条）")

    def test_gate_decision_logged_for_learning(self):
        self.bot.handle(self._event())
        path = self.tmp / "group-decisions.jsonl"
        self.assertTrue(path.exists())
        row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
        self.assertIn("agent_action", row)
        self.assertIn("gate_respond", row)
        self.assertEqual(row["agent_action"], "spoke")

    def test_gate_decision_uses_current_history(self):
        self.bot.handle(self._event("甲说的话", mid=1))
        # 门控判定时 history 里应当有当前这条
        self.assertTrue(
            any("甲说的话" in line for line in self.gate.history))


if __name__ == "__main__":
    unittest.main()
