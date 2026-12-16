import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.acpclient import context_block  # noqa: E402
from eel.gate import Gate  # noqa: E402
from eel.onebot import Incoming  # noqa: E402


class TestGateContext(unittest.TestCase):
    def test_recent_context_excludes_last(self):
        gate = Gate(mode="off")
        for line in ("甲：a", "乙：b", "丙：c"):
            gate.remember(line)
        self.assertEqual(gate.recent_context(limit=2),
                         ["甲：a", "乙：b"])

    def test_recent_context_can_include_last(self):
        gate = Gate(mode="off")
        gate.remember("甲：a")
        self.assertEqual(gate.recent_context(limit=2, exclude_last=False),
                         ["甲：a"])

    def test_empty_history(self):
        self.assertEqual(Gate(mode="off").recent_context(), [])


class TestContextBlock(unittest.TestCase):
    def test_empty_returns_empty(self):
        self.assertEqual(context_block([]), "")

    def test_includes_lines_and_instruction(self):
        block = context_block(["甲：今晚打原神吗", "乙：打"])
        self.assertIn("群聊上下文", block)
        self.assertIn("今晚打原神吗", block)
        self.assertIn("打", block)
        self.assertIn("不要逐条复述", block)

    def test_limits_lines(self):
        lines = [f"甲：第{i}条" for i in range(20)]
        block = context_block(lines, max_lines=3)
        self.assertIn("第19条", block)
        self.assertNotIn("第16条", block)

    def test_truncates_long_line(self):
        block = context_block(["甲：" + "长" * 500], max_chars=20)
        self.assertLess(len(block), 200)


class TestIncomingField(unittest.TestCase):
    def test_context_defaults_empty(self):
        incoming = Incoming(scope="group", peer_id=1, user_id=2, text="hi")
        self.assertEqual(incoming.context, [])

    def test_context_can_be_set(self):
        incoming = Incoming(scope="group", peer_id=1, user_id=2, text="hi")
        incoming.context = ["甲：在吗"]
        self.assertEqual(incoming.context, ["甲：在吗"])


if __name__ == "__main__":
    unittest.main()
