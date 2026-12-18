import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.onebot import Bot  # noqa: E402


class FakeClient:
    def __init__(self):
        self.sent = []

    def send(self, incoming, text):
        self.sent.append(text)
        return True


class Session:
    def say(self, incoming):
        return {"reply": "你好"}


class TestQuickReplyContract(unittest.TestCase):
    def test_never_returns_reply_but_does_not_send(self):
        client = FakeClient()
        bot = Bot(client, lambda inc: Session(),
                  allowlist=AllowList(groups={900}), send_mode="never")
        event = {"post_type": "message", "message_type": "group",
                 "group_id": 900, "user_id": 42, "self_id": 1,
                 "message_id": 5, "raw_message": "在吗",
                 "sender": {"nickname": "甲"}}
        result = bot.handle(event)
        # NapCat quick-reply：响应里的 reply 会被自动发回（群聊带引用）
        self.assertEqual(result.get("reply"), "你好")
        self.assertEqual(result.get("skipped"), "send-disabled")
        self.assertEqual(client.sent, [], "桥自己不能再发，否则会重复")


if __name__ == "__main__":
    unittest.main()
