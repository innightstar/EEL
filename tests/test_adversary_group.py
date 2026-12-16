import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.adversary import Adversary  # noqa: E402


class TestAdversaryGroupContext(unittest.TestCase):
    def test_group_context_reaches_critic(self):
        seen = {}

        def call(prompt):
            seen["prompt"] = prompt
            return '{"verdict": "pass", "issues": [], "severity": 0}'

        Adversary(call=call).review(
            question="小林你怎么了",
            reply="他刚说他热，估计正蔫在哪儿找阴凉呢。",
            group_context="- 小林：今天好热")
        self.assertIn("小林：今天好热", seen["prompt"])
        self.assertIn("群聊上下文", seen["prompt"])
        self.assertIn("不要因为", seen["prompt"] or "")
        self.assertIn("unsupported", seen["prompt"])

    def test_no_group_context_says_so(self):
        seen = {}

        def call(prompt):
            seen["prompt"] = prompt
            return '{"verdict": "pass", "issues": [], "severity": 0}'

        Adversary(call=call).review(question="q", reply="r")
        self.assertIn("本轮无群聊上下文", seen["prompt"])


if __name__ == "__main__":
    unittest.main()
