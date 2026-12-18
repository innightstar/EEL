import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.gate import Decision, Gate, MIC_PROMPT, _at_me, parse  # noqa: E402
from eel.onebot import Bot, parse_event  # noqa: E402


class Fake:
    def __init__(self, text="", segments=None, self_id=242649208,
                 sender="某人", uid=1, scope="group"):
        self.text = text
        self.segments = segments or []
        self.self_id = self_id
        self.sender_name = sender
        self.user_id = uid
        self.scope = scope


def event(text, segments=None, self_id=242649208, uid=2651208410):
    return {"post_type": "message", "message_type": "group",
            "group_id": 263735866, "user_id": uid, "self_id": self_id,
            "message_id": 1, "sender": {"nickname": "某人"},
            "message": segments or [{"type": "text", "data": {"text": text}}]}


def verdict(respond, role="", angle="", confidence=0.8, reason="x"):
    return json.dumps({"respond": respond, "role": role, "angle": angle,
                       "confidence": confidence, "reason": reason},
                      ensure_ascii=False)


class TestMention(unittest.TestCase):
    def test_at_segment(self):
        self.assertTrue(_at_me([{"type": "at", "data": {"qq": "242649208"}}],
                               242649208))

    def test_other_qq(self):
        self.assertFalse(_at_me([{"type": "at", "data": {"qq": "999"}}],
                                242649208))

    def test_cq_fallback(self):
        self.assertTrue(_at_me([], 242649208, "[CQ:at,qq=242649208] 在吗"))


class TestParse(unittest.TestCase):
    def test_explicit_no_reply(self):
        data = parse(verdict(False, reason="插不上"))
        self.assertFalse(data["respond"])
        self.assertEqual(data["role"], "")

    def test_reply_with_role(self):
        data = parse(verdict(True, "supplement", "补充边界情况"))
        self.assertTrue(data["respond"])
        self.assertEqual(data["role"], "supplement")
        self.assertIn("边界", data["angle"])

    def test_unknown_role_falls_back_to_supplement(self):
        data = parse(verdict(True, "乱写"))
        self.assertEqual(data["role"], "supplement")

    def test_garbage_is_no_reply(self):
        data = parse("我觉得应该回")
        self.assertFalse(data["respond"])
        self.assertIn("JSON", data["reason"])

    def test_string_true(self):
        data = parse('{"respond": "true", "role": "banter", "confidence": 0.9}')
        self.assertTrue(data["respond"])


class TestDecision(unittest.TestCase):
    def test_no_reply_renders_empty(self):
        self.assertEqual(Decision(False, role="").render_angle(), "")

    def test_reply_renders_role_and_angle(self):
        text = Decision(True, role="supplement", angle="补充边界情况").render_angle()
        self.assertIn("补充者", text)
        self.assertIn("补充边界情况", text)

    def test_correct_demands_evidence(self):
        text = Decision(True, role="correct").render_angle()
        self.assertIn("依据", text)

    def test_banter_demands_no_lecture(self):
        text = Decision(True, role="banter").render_angle()
        self.assertIn("不需要信息量", text)


class TestGateDecide(unittest.TestCase):
    def test_mention_skips_classifier(self):
        calls = []
        gate = Gate(mode="semantic",
                    call=lambda p: calls.append(p) or verdict(True, "answer"))
        decision = gate.decide(Fake(segments=[
            {"type": "at", "data": {"qq": "242649208"}}], text="你好"))
        self.assertTrue(decision.respond)
        self.assertEqual(decision.role, "answer")
        self.assertEqual(calls, [], "被点名不该再花一次判定调用")

    def test_explicit_no_reply_respected(self):
        gate = Gate(mode="semantic",
                    call=lambda p: verdict(False, reason="插不上"))
        decision = gate.decide(Fake(text="今天好热啊"))
        self.assertFalse(decision.respond)
        self.assertEqual(decision.role, "")
        self.assertIn("插不上", decision.reason)

    def test_participates_without_mention(self):
        """放宽之后：没人 @ 也能以补充者身份进入。"""
        gate = Gate(mode="semantic",
                    call=lambda p: verdict(True, "supplement", "补充 quorum 细节"))
        decision = gate.decide(Fake(text="哨兵的 quorum 到底怎么算的"))
        self.assertTrue(decision.respond)
        self.assertEqual(decision.role, "supplement")

    def test_low_confidence_is_no_reply(self):
        gate = Gate(mode="semantic", min_confidence=0.5,
                    call=lambda p: verdict(True, "supplement",
                                           confidence=0.3))
        self.assertFalse(gate.decide(Fake(text="嗯")).respond)

    def test_two_others_talking_blocks(self):
        gate = Gate(mode="semantic", call=lambda p: verdict(True, "answer"))
        gate.remember("甲：你这个版本不对")
        gate.remember("乙：那你说怎么才对")
        decision = gate.decide(Fake(text="我来解释一下"))
        self.assertFalse(decision.respond)
        self.assertIn("互相接话", decision.reason)

    def test_one_speaker_twice_does_not_block(self):
        gate = Gate(mode="semantic", call=lambda p: verdict(True, "banter"))
        gate.remember("甲：今天好热")
        gate.remember("甲：热死了")
        self.assertTrue(gate.decide(Fake(text="确实")).respond)

    def test_mention_only_mode(self):
        gate = Gate(mode="mention", call=lambda p: verdict(True, "answer"))
        self.assertFalse(gate.decide(Fake(text="随便聊聊")).respond)

    def test_off_mode_always(self):
        self.assertTrue(Gate(mode="off").decide(Fake(text="x")).respond)

    def test_classifier_error_is_no_reply(self):
        def boom(prompt):
            raise RuntimeError("模型挂了")

        decision = Gate(mode="semantic", call=boom).decide(Fake(text="嗯"))
        self.assertFalse(decision.respond)
        self.assertIn("异常", decision.reason)


class TestMicGatePrompt(unittest.TestCase):
    def test_mic_prompt_is_used_and_direct(self):
        calls = []
        gate = Gate(mode="semantic", call=lambda p: calls.append(p) or
                    verdict(True, "answer"), prompt=MIC_PROMPT,
                    bot_name="鲸鱼娘")
        decision = gate.decide(Fake(text="在吗", sender="房间", scope="private"))
        self.assertTrue(decision.respond)
        self.assertEqual(len(calls), 1)
        self.assertIn("房间里的麦克风", calls[0])
        self.assertIn("鲸鱼娘", calls[0])

    def test_loose_policy_is_encoded(self):
        self.assertIn("宽松", MIC_PROMPT)
        self.assertIn("优先接", MIC_PROMPT)

    def test_background_rejected(self):
        gate = Gate(mode="semantic", prompt=MIC_PROMPT,
                    call=lambda p: verdict(False, reason="背景陈述"))
        decision = gate.decide(Fake(text="今天天气真不错", sender="房间",
                                    scope="private"))
        self.assertFalse(decision.respond)
        self.assertIn("背景", decision.reason)


class TestBotGate(unittest.TestCase):
    def _bot(self, gate, chat):
        allow = type("A", (), {"allows": lambda self, inc: (True, "")})()
        client = type("C", (), {"send": lambda *a, **k: None,
                                "recent_self_texts": lambda *a, **k: []})()
        return Bot(client=client, session_for=lambda inc: chat, allowlist=allow,
                   send_mode="never", gate=gate)

    def test_gate_cannot_veto_the_agents_reply(self):
        """门控后置只产标签：Agent 必须收到每条准入消息，Agent 的选择生效。"""
        class Chat:
            def __init__(self):
                self.calls = 0

            def say(self, text):
                self.calls += 1
                return {"reply": "hi"}

        chat = Chat()
        gate = Gate(mode="semantic", call=lambda p: verdict(False))
        out = self._bot(gate, chat).handle(event("今天好热"))
        self.assertEqual(chat.calls, 1, "Agent 要看得到被门控拦下的消息")
        self.assertNotEqual(out.get("skipped"), "no-reply",
                            "门控不能否决 Agent 的回复")

    def test_participation_reaches_session(self):
        class Chat:
            def __init__(self):
                self.calls = 0

            def say(self, text):
                self.calls += 1
                return {"reply": "嗯"}

        chat = Chat()
        gate = Gate(mode="semantic",
                    call=lambda p: verdict(True, "supplement", "补充一句"))
        self._bot(gate, chat).handle(event("哨兵 quorum 怎么算"))
        self.assertEqual(chat.calls, 1)


if __name__ == "__main__":
    unittest.main()

