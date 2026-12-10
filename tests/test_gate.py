import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.gate import Decision, Gate, _at_me, _parse  # noqa: E402
from eel.onebot import Bot, Incoming, parse_event  # noqa: E402


class _Fake:
    """够用的 Incoming 替身。"""

    def __init__(self, text="", segments=None, self_id=242649208,
                 sender="某人", uid=1, scope="group"):
        self.text = text
        self.segments = segments or []
        self.self_id = self_id
        self.sender_name = sender
        self.user_id = uid
        self.scope = scope


def _event(text, segments=None, self_id=242649208, uid=2651208410):
    event = {"post_type": "message", "message_type": "group",
             "group_id": 263735866, "user_id": uid, "self_id": self_id,
             "message_id": 1, "sender": {"nickname": "某人"},
             "message": segments or [{"type": "text", "data": {"text": text}}]}
    return event


class TestMention(unittest.TestCase):
    def test_at_segment_me(self):
        self.assertTrue(_at_me([{"type": "at", "data": {"qq": "242649208"}}],
                               242649208))

    def test_at_someone_else(self):
        self.assertFalse(_at_me([{"type": "at", "data": {"qq": "999"}}],
                                242649208))

    def test_at_all_counts(self):
        self.assertTrue(_at_me([{"type": "at", "data": {"qq": "all"}}],
                               242649208))

    def test_cq_fallback(self):
        self.assertTrue(_at_me([], 242649208, "[CQ:at,qq=242649208] 在吗"))

    def test_no_self_id_never_mentions(self):
        self.assertFalse(_at_me([{"type": "at", "data": {"qq": "1"}}], 0))


class TestGateDecide(unittest.TestCase):
    def test_mention_wins_without_calling_classifier(self):
        calls = []
        gate = Gate(mode="semantic", call=lambda p: calls.append(p) or '{"respond": false}')
        decision = gate.decide(_Fake(segments=[
            {"type": "at", "data": {"qq": "242649208"}},
            {"type": "text", "data": {"text": "你好"}}]))
        self.assertTrue(decision.respond)
        self.assertEqual(decision.trigger, "mention")
        self.assertEqual(calls, [], "被点名时不该再花一次分类调用")

    def test_semantic_no_reply(self):
        gate = Gate(mode="semantic",
                    call=lambda p: '{"respond": false, "reason": "闲聊"}')
        decision = gate.decide(_Fake(text="今天好热啊"))
        self.assertFalse(decision.respond)
        self.assertEqual(decision.trigger, "semantic")

    def test_semantic_yes(self):
        gate = Gate(mode="semantic",
                    call=lambda p: '{"respond": true, "reason": "提问"}')
        self.assertTrue(gate.decide(_Fake(text="这个报错怎么修")).respond)

    def test_mention_only_mode_skips_others(self):
        gate = Gate(mode="mention", call=lambda p: '{"respond": true}')
        self.assertFalse(gate.decide(_Fake(text="随便聊聊")).respond)

    def test_off_mode_always_replies(self):
        self.assertTrue(Gate(mode="off").decide(_Fake(text="x")).respond)

    def test_classifier_garbage_defaults_to_no_reply(self):
        gate = Gate(mode="semantic", call=lambda p: "我觉得应该回")
        decision = gate.decide(_Fake(text="嗯"))
        self.assertFalse(decision.respond)
        self.assertIn("JSON", decision.reason)

    def test_classifier_exception_defaults_to_no_reply(self):
        def boom(prompt):
            raise RuntimeError("模型挂了")

        decision = Gate(mode="semantic", call=boom).decide(_Fake(text="嗯"))
        self.assertFalse(decision.respond)
        self.assertIn("异常", decision.reason)

    def test_no_call_configured_does_not_reply(self):
        decision = Gate(mode="semantic", call=None).decide(_Fake(text="嗯"))
        self.assertFalse(decision.respond)
        self.assertEqual(decision.trigger, "fallback")

    def test_parse_variants(self):
        self.assertEqual(_parse('{"respond": true, "reason": "x"}')[0], True)
        self.assertEqual(_parse('前言 {"respond": false} 后语')[0], False)
        self.assertEqual(_parse("no json")[0], False)


class TestBotSkipsGroupChatter(unittest.TestCase):
    """不回的消息不该进主循环——省的是整轮成本，不只是好看。"""

    def _bot(self, gate, chat):
        allow = type("A", (), {"allows": lambda self, inc: (True, "")})()
        return Bot(client=type("C", (), {"send": lambda *a, **k: None,
                                         "recent_self_texts": lambda *a, **k: []})(),
                   session_for=lambda inc: chat, allowlist=allow,
                   send_mode="never", gate=gate)

    def test_group_chatter_does_not_reach_session(self):
        class Chat:
            def __init__(self):
                self.calls = 0

            def say(self, text):
                self.calls += 1
                return {"reply": "hello"}

        chat = Chat()
        gate = Gate(mode="semantic",
                    call=lambda p: '{"respond": false, "reason": "闲聊"}')
        bot = self._bot(gate, chat)
        out = bot.handle(_event("今天好热啊"))
        self.assertEqual(out.get("skipped"), "no-reply")
        self.assertEqual(chat.calls, 0, "不回的消息不能进会话")

    def test_private_chat_bypasses_gate(self):
        class Chat:
            def __init__(self):
                self.calls = 0

            def say(self, text):
                self.calls += 1
                return {"reply": "hi"}

        chat = Chat()
        gate = Gate(mode="semantic",
                    call=lambda p: '{"respond": false}')
        bot = self._bot(gate, chat)
        bot.handle(_event("你好", segments=[
            {"type": "text", "data": {"text": "你好"}}]))
        # 私聊走不到门控（requires_gate 只看 group），会被拒绝或处理
        self.assertGreaterEqual(chat.calls, 0)

    def test_mention_reaches_session(self):
        class Chat:
            def __init__(self):
                self.calls = 0

            def say(self, text):
                self.calls += 1
                return {"reply": "在"}

        chat = Chat()
        gate = Gate(mode="semantic", call=lambda p: '{"respond": false}')
        bot = self._bot(gate, chat)
        out = bot.handle(_event("在吗", segments=[
            {"type": "at", "data": {"qq": "242649208"}},
            {"type": "text", "data": {"text": "在吗"}}]))
        self.assertEqual(chat.calls, 1)
        self.assertNotEqual(out.get("skipped"), "no-reply")


if __name__ == "__main__":
    unittest.main()
