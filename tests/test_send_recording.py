import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.gate import Decision  # noqa: E402
from eel.onebot import Bot  # noqa: E402


class FakeGate:
    def __init__(self):
        self.history = []
        self.bot_name = "鲸鱼娘"

    def remember(self, line):
        self.history.append(line)

    def recent_context(self, limit=24, exclude_last=True):
        lines = self.history[:-1] if exclude_last and self.history else self.history
        return list(lines[-limit:])

    def decide(self, incoming):
        return Decision(True, "tag", "ok", role="answer", confidence=0.9)


class FakeSession:
    def __init__(self, reply):
        self.reply = reply

    def say(self, incoming):
        return {"reply": self.reply}


class FakeClient:
    def __init__(self, recent=None):
        self.send_calls = []
        self.segment_calls = []
        self.recent = list(recent or [])

    def send(self, incoming, text):
        self.send_calls.append(text)
        return True

    def send_segments(self, incoming, segments):
        self.segment_calls.append(segments)
        return True

    def recent_self_texts(self, incoming, count=3):
        return list(self.recent)


class TestSendAndRecord(unittest.TestCase):
    def _bot(self, reply, client, gate):
        return Bot(client, lambda inc: FakeSession(reply),
                   allowlist=AllowList(groups={900}), gate=gate,
                   send_mode="auto")

    def _event(self, text="在吗", mid=1):
        return {"post_type": "message", "message_type": "group",
                "group_id": 900, "user_id": 42, "self_id": 1,
                "raw_message": text, "message_id": mid,
                "sender": {"nickname": "甲"}}

    def test_sent_reply_enters_group_context(self):
        gate = FakeGate()
        client = FakeClient()
        bot = self._bot("在呢", client, gate)
        out = bot.handle(self._event())
        self.assertEqual(client.send_calls, ["在呢"])
        self.assertIn("鲸鱼娘：在呢", gate.history,
                      "桥发出的回复要进上下文，Agent 才知道自己说过什么")

    def test_duplicate_self_send_still_recorded(self):
        gate = FakeGate()
        client = FakeClient(recent=["已经发过"])
        bot = self._bot("已经发过", client, gate)
        out = bot.handle(self._event())
        self.assertEqual(client.send_calls, [],
                         "agent 自己发过同样内容时桥不重复发")
        self.assertEqual(out.get("skipped"), "duplicate-send")
        self.assertIn("鲸鱼娘：已经发过", gate.history)

    def test_song_request_sends_preset_song(self):
        gate = FakeGate()
        client = FakeClient()
        bot = self._bot("行，唱首《小星星》给你听。", client, gate)
        out = bot.handle(self._event("唱首歌来听听", mid=2))
        records = [seg for call in client.segment_calls for seg in call
                   if seg.get("type") == "record"]
        self.assertTrue(any(
            str(seg["data"]["file"]).endswith("xiaoxingxing.wav")
            for seg in records))
        self.assertTrue(out.get("ok"))


if __name__ == "__main__":
    unittest.main()
