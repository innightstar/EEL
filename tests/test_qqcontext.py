import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.onebot import parse_event  # noqa: E402
from eel.qqtext import for_agent, render_segments  # noqa: E402


def _event(**kw):
    base = {"post_type": "message", "message_type": "group",
            "group_id": 263735866, "user_id": 2651208410,
            "self_id": 242649208, "message_id": 111,
            "sender": {"nickname": "菲尔摩杰格", "card": "天火魔龙"},
            "message": [{"type": "text", "data": {"text": "你好"}}]}
    base.update(kw)
    return base


class TestSenderIdentity(unittest.TestCase):
    """agent 必须知道谁在说话，但拿不到 message_id。"""

    def test_group_header_has_sender_and_group(self):
        text = for_agent(parse_event(_event()))
        self.assertIn("[场景] 群聊 263735866", text)
        self.assertIn("天火魔龙", text)
        self.assertIn("2651208410", text)

    def test_private_header_says_private(self):
        event = _event(message_type="private")
        event.pop("group_id")
        text = for_agent(parse_event(event))
        self.assertIn("私聊", text)

    def test_nickname_used_when_card_missing(self):
        event = _event(sender={"nickname": "只有昵称"})
        text = for_agent(parse_event(event))
        self.assertIn("只有昵称", text)

    def test_message_id_is_never_leaked(self):
        text = for_agent(parse_event(_event(message_id=987654321)))
        self.assertNotIn("987654321", text)

    def test_cq_strings_are_not_leaked(self):
        event = _event(message=[{"type": "text",
                                 "data": {"text": "[CQ:reply,id=42] 在吗"}}])
        text = for_agent(parse_event(event))
        self.assertNotIn("[CQ:", text)
        self.assertIn("在吗", text)


class TestSegments(unittest.TestCase):
    """图片/表情/@/引用要变成可读信息，不能只剩文字。"""

    def test_image_url_is_kept(self):
        text = render_segments([
            {"type": "text", "data": {"text": "看这个"}},
            {"type": "image", "data": {"url": "https://x/a.png"}}])
        self.assertIn("图片", text)
        self.assertIn("https://x/a.png", text)

    def test_image_falls_back_to_file_name(self):
        text = render_segments([{"type": "image",
                                 "data": {"file": "abc.image"}}])
        self.assertIn("abc.image", text)

    def test_face_is_labeled(self):
        text = render_segments([{"type": "face", "data": {"id": "178"}}])
        self.assertIn("表情", text)
        self.assertIn("178", text)

    def test_at_all_vs_specific(self):
        self.assertIn("@所有人", render_segments(
            [{"type": "at", "data": {"qq": "all"}}]))
        self.assertIn("@(123)", render_segments(
            [{"type": "at", "data": {"qq": "123"}}]))

    def test_reply_marker_without_id(self):
        text = render_segments([{"type": "reply", "data": {"id": "555"}},
                                {"type": "text", "data": {"text": "回你"}}])
        self.assertIn("[回复某条消息]", text)
        self.assertNotIn("555", text)

    def test_unknown_segment_ignored_not_crashed(self):
        text = render_segments([{"type": "weird", "data": {}},
                                {"type": "text", "data": {"text": "ok"}}])
        self.assertIn("ok", text)

    def test_empty_segments_uses_fallback(self):
        self.assertIn("fallback", render_segments([], fallback_text="fallback"))

    def test_image_only_message_is_not_empty(self):
        text = for_agent(parse_event(_event(message=[
            {"type": "image", "data": {"url": "https://x/b.png"}}])))
        self.assertIn("https://x/b.png", text)


class TestIdempotent(unittest.TestCase):
    def test_double_render_is_stable(self):
        once = for_agent(parse_event(_event()))
        self.assertEqual(for_agent(once), once)


if __name__ == "__main__":
    unittest.main()
