import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.qqtext import is_no_reply  # noqa: E402


class TestNoReply(unittest.TestCase):
    def test_marker(self):
        self.assertTrue(is_no_reply("[[不回]]"))
        self.assertTrue(is_no_reply("[不回]"))
        self.assertTrue(is_no_reply("（不回）"))

    def test_marker_with_text(self):
        self.assertTrue(is_no_reply("我不接。[[不回]]"))

    def test_normal_reply(self):
        self.assertFalse(is_no_reply("哼，在呢。"))
        self.assertFalse(is_no_reply(""))
        self.assertFalse(is_no_reply("不回的话我就不说了"))


if __name__ == "__main__":
    unittest.main()
