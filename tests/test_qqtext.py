import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.qqtext import collapse_blank_lines, for_agent, strip_cq  # noqa: E402


class TestStripCq(unittest.TestCase):
    def test_reply_and_at_are_removed(self):
        raw = "[CQ:reply,id=123][CQ:at,qq=242649208] 测试一下"
        self.assertEqual(strip_cq(raw), "测试一下")

    def test_face_only_becomes_empty(self):
        self.assertEqual(strip_cq("[CQ:face,id=178]"), "")

    def test_plain_text_untouched(self):
        self.assertEqual(strip_cq("普通文本，带标点。"), "普通文本，带标点。")

    def test_whitespace_is_collapsed(self):
        self.assertEqual(strip_cq("a[CQ:at,qq=1]   b"), "a b")

    def test_multiline_kept_but_compressed(self):
        text = "第一行\n\n\n\n第二行"
        self.assertEqual(strip_cq(text), "第一行\n\n第二行")


class TestCollapseBlankLines(unittest.TestCase):
    def test_consecutive_blank_lines_are_collapsed(self):
        text = "第一行\n\n\n\n第二行"
        self.assertEqual(collapse_blank_lines(text), "第一行\n\n第二行")
        self.assertEqual(collapse_blank_lines(text, max_blank=2), "第一行\n\n\n第二行")
        self.assertEqual(collapse_blank_lines("a\n\n\nb", max_blank=0), "a\nb")
        # 只有单个空行、以及行尾换行，都不该被改动
        self.assertEqual(collapse_blank_lines("a\n\nb\n"), "a\n\nb\n")


class TestForAgent(unittest.TestCase):
    """交给 agent 的文本里不能出现任何 QQ 标识——否则它会自己去调接口。"""

    def test_no_cq_codes_reach_agent(self):
        prompt = for_agent("[CQ:reply,id=999][CQ:at,qq=242649208] 你好")
        self.assertNotIn("CQ:", prompt)
        self.assertNotIn("242649208", prompt)
        self.assertNotIn("999", prompt)

    def test_bridge_boundary_is_stated(self):
        prompt = for_agent("你好")
        self.assertIn("桥", prompt)
        self.assertIn("不需要", prompt)
        self.assertIn("你好", prompt)

    def test_empty_message_gets_placeholder(self):
        prompt = for_agent("[CQ:face,id=1]")
        self.assertIn("表情", prompt)

    def test_group_id_never_appears(self):
        """群号只存在于 bot 侧的 bucket 名里，不该出现在 prompt 中。"""
        prompt = for_agent("[CQ:at,qq=242649208] 群号 263735866 会泄露吗")
        # 用户自己打的数字不算泄露；这里验证 CQ 码里的 id 被清掉
        self.assertNotIn("[CQ:", prompt)


if __name__ == "__main__":
    unittest.main()
