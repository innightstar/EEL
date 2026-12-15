import sys
import threading
import unittest

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.adversary import Adversary  # noqa: E402


class TestAdversaryMemory(unittest.TestCase):
    def test_memory_block_reaches_critic(self):
        seen = {}

        def call(prompt):
            seen["prompt"] = prompt
            return '{"verdict": "pass", "issues": [], "severity": 0}'

        Adversary(call=call).review(
            question="我之前说过希望你回话多长？",
            reply="记忆里记的：没『详细』这类词时给最短回答。",
            memory_block="[已知] 回答长度控制规则：…")
        self.assertIn("回答长度控制规则", seen["prompt"])
        self.assertIn("不要判 unsupported", seen["prompt"])

    def test_no_memory_says_so(self):
        seen = {}

        def call(prompt):
            seen["prompt"] = prompt
            return '{"verdict": "pass", "issues": [], "severity": 0}'

        Adversary(call=call).review(question="q", reply="r")
        self.assertIn("本轮无记忆条目", seen["prompt"])
