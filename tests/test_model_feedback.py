import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import ModelFeedback, parse_feedback  # noqa: E402


def _brief(**kw):
    base = dict(task="t", quality=1.0,
                options=[Option("compress-1", "合并两步"),
                         Option("plan-pro", "补齐计划")])
    base.update(kw)
    return build(**base)


class TestParseFeedback(unittest.TestCase):
    def test_valid_choice(self):
        fb = parse_feedback('{"choice": "compress-1", "why": "可交付后应压成本"}', _brief())
        self.assertEqual(fb.choice, "compress-1")
        self.assertFalse(fb.escalate)

    def test_fenced_json_is_accepted(self):
        text = '```json\n{"choice": "plan-pro", "why": "先补能力"}\n```'
        self.assertEqual(parse_feedback(text, _brief(quality=0.4)).choice, "plan-pro")

    def test_unknown_option_is_not_obeyed(self):
        fb = parse_feedback('{"choice": "不存在", "why": "看起来不错"}', _brief())
        self.assertIsNone(fb.choice)
        self.assertTrue(fb.escalate)

    def test_rejected_option_is_not_reproposed(self):
        fb = parse_feedback('{"choice": "compress-1", "why": "再试一次"}',
                            _brief(rejects=[{"id": "compress-1", "why": "无收益"}]))
        self.assertIsNone(fb.choice)
        self.assertIn("被拒", fb.why)

    def test_missing_why_is_rejected(self):
        fb = parse_feedback('{"choice": "compress-1"}', _brief())
        self.assertIsNone(fb.choice)
        self.assertIn("理由", fb.why)

    def test_garbage_escalates(self):
        self.assertTrue(parse_feedback("随便说两句", _brief()).escalate)
        self.assertTrue(parse_feedback("", _brief()).escalate)
        self.assertTrue(parse_feedback("[1,2,3]", _brief()).escalate)

    def test_null_choice_is_escalation(self):
        fb = parse_feedback('{"choice": null, "why": "没有合适动作"}', _brief())
        self.assertIsNone(fb.choice)
        self.assertTrue(fb.escalate)


class TestModelFeedback(unittest.TestCase):
    def test_call_receives_the_brief_text(self):
        seen = {}

        def call(prompt: str) -> str:
            seen["prompt"] = prompt
            return '{"choice": "plan-pro", "why": "先补能力"}'

        agent = ModelFeedback(call)
        fb = agent.propose(_brief(quality=0.3))
        self.assertEqual(fb.choice, "plan-pro")
        self.assertIn("与基准的一致度", seen["prompt"])
        self.assertIn("plan-pro", seen["prompt"])

    def test_transport_is_not_coupled(self):
        """契约里不该出现任何具体传输（HTTP / WS / ACP）。"""
        text = (ROOT / "eel" / "feedback.py").read_text(encoding="utf-8")
        for word in ("urllib", "requests", "websocket", "api.deepseek.com"):
            self.assertNotIn(word, text, f"feedback.py 里出现了传输细节：{word}")


if __name__ == "__main__":
    unittest.main()
