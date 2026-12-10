import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.acpclient import AcpBackedChat  # noqa: E402
from eel.adversary import (  # noqa: E402
    Adversary,
    Critique,
    Issue,
    parse,
    revision_prompt,
)

PASS = '{"verdict": "pass", "issues": [], "revise_instruction": ""}'
REVISE = ('{"verdict": "revise", "issues": [{"type": "shallow", '
          '"detail": "只复述了问题", "fix": "给出具体数字"}], '
          '"revise_instruction": "补上数据"}')
FENCED = '```json\n' + PASS + '\n```'
GARBAGE = '我觉得还行吧，没什么问题。'


class TestParse(unittest.TestCase):
    def test_plain_json(self):
        self.assertEqual(parse(PASS).verdict, "pass")

    def test_fenced_json(self):
        self.assertEqual(parse(FENCED).verdict, "pass")

    def test_revise_with_issue(self):
        critique = parse(REVISE)
        self.assertEqual(critique.verdict, "revise")
        self.assertEqual(critique.issues[0].type, "shallow")
        self.assertTrue(critique.needs_revision)

    def test_garbage_is_unknown_not_crash(self):
        critique = parse(GARBAGE)
        self.assertEqual(critique.verdict, "unknown")
        self.assertFalse(critique.needs_revision)
        self.assertIn("JSON", critique.error)

    def test_illegal_verdict_is_unknown(self):
        self.assertEqual(parse('{"verdict": "maybe"}').verdict, "unknown")

    def test_unknown_issue_type_falls_back(self):
        critique = parse('{"verdict":"revise","issues":[{"type":"奇怪","detail":"x"}]}')
        self.assertEqual(critique.issues[0].type, "unsupported")

    def test_empty_reply_does_not_matter_here(self):
        self.assertEqual(parse("").verdict, "unknown")


class TestAdversary(unittest.TestCase):
    def test_disabled_passes_without_calling(self):
        called = []
        adv = Adversary(call=lambda p: called.append(p) or PASS, enabled=False)
        self.assertEqual(adv.review("q", "a").verdict, "pass")
        self.assertEqual(called, [])

    def test_caller_error_does_not_block(self):
        def boom(prompt):
            raise RuntimeError("模型挂了")

        critique = Adversary(call=boom).review("q", "a")
        self.assertEqual(critique.verdict, "unknown")
        self.assertIn("裁判调用失败", critique.error)

    def test_revision_prompt_lists_issues(self):
        text = revision_prompt(parse(REVISE))
        self.assertIn("shallow", text)
        self.assertIn("补上数据", text)
        self.assertIn("重写", text)


class _Sessions:
    """第一次回 A（浅），重写时回 B（改好了）。"""

    def __init__(self):
        self.calls = []

    def ask(self, bucket, text, timeout=0, images=None):
        self.calls.append(text)
        revised = "重写" in text

        class R:
            ok = True
            text = "改好的版本：具体是 42。" if revised else "这个嘛，看情况。"
            stop_reason = "end_turn"
            seconds = 0.1

            def to_dict(self):
                return {"ok": True, "chars": len(self.text)}
        return R()


class _Cold:
    def __init__(self):
        self.records = []

    def put(self, kind, key, payload, producer=""):
        self.records.append(payload)


class TestRevisionFlow(unittest.TestCase):
    def test_revise_triggers_one_rewrite(self):
        sessions = _Sessions()
        cold = _Cold()
        chat = AcpBackedChat("b", sessions, cold,
                             adversary=Adversary(call=lambda p: REVISE))
        out = chat.say("多深？")
        self.assertEqual(len(sessions.calls), 2, "应当询一次 + 重写一次")
        self.assertIn("42", out["reply"])
        self.assertTrue(cold.records[-1].get("revised"))

    def test_pass_does_not_rewrite(self):
        sessions = _Sessions()
        chat = AcpBackedChat("b", sessions, _Cold(),
                             adversary=Adversary(call=lambda p: PASS))
        chat.say("q")
        self.assertEqual(len(sessions.calls), 1)

    def test_unknown_verdict_does_not_rewrite(self):
        sessions = _Sessions()
        chat = AcpBackedChat("b", sessions, _Cold(),
                             adversary=Adversary(call=lambda p: GARBAGE))
        chat.say("q")
        self.assertEqual(len(sessions.calls), 1, "裁判崩了不能卡住对话")

    def test_rewrite_is_bounded_to_one(self):
        sessions = _Sessions()
        chat = AcpBackedChat("b", sessions, _Cold(),
                             adversary=Adversary(call=lambda p: REVISE))
        chat.say("q")
        self.assertLessEqual(len(sessions.calls), 2,
                             "最多一次重写，不能来回抬杠")


if __name__ == "__main__":
    unittest.main()
