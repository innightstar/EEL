import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.acpclient import AcpBackedChat  # noqa: E402
from eel.onebot import Incoming, parse_event  # noqa: E402
from eel.song import SongReply, request_name, song_for_request  # noqa: E402


class _Sessions:
    def __init__(self):
        self.calls = []

    def ask(self, bucket, text, timeout=0, images=None):
        self.calls.append(text)

        class R:
            ok = True
            text = "好。"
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


class TestSongRequest(unittest.TestCase):
    def test_examples(self):
        self.assertEqual(request_name("在吗唱首歌来听一下"), "小星星")
        self.assertEqual(request_name("在吗首歌来听一下"), "小星星")
        self.assertEqual(request_name("唱首歌来听听"), "小星星")
        self.assertEqual(request_name("唱一首"), "小星星")
        self.assertEqual(request_name("来首歌"), "小星星")
        self.assertEqual(request_name("唱小星星"), "小星星")
        self.assertEqual(request_name("能唱首歌吗"), "小星星")
        self.assertEqual(request_name("唱歌给我听"), "小星星")
        self.assertEqual(request_name("我想听你唱歌"), "小星星")
        self.assertEqual(request_name("放首歌来听"), "小星星")

    def test_not_a_song_request(self):
        for text in ("你会唱歌吗", "你可以的，我刚给你新增的能力",
                     "你唱歌真好听", "这首歌真好听", "现在能说话了吗",
                     "今天天气真不错"):
            self.assertIsNone(request_name(text), text)

    def test_song_file_exists(self):
        path = song_for_request("唱首歌来听听")
        self.assertIsNotNone(path)
        self.assertTrue(path.is_file())
        self.assertGreater(path.stat().st_size, 1000)

    def test_song_reply_shape(self):
        reply = SongReply(text="好。", song=Path("x.wav"))
        self.assertEqual(reply.text, "好。")
        self.assertEqual(reply.song.name, "x.wav")

    def test_prompt_tells_agent_voice_and_song_capability(self):
        sessions = _Sessions()
        chat = AcpBackedChat("b", sessions, _Cold())
        chat.say("唱首歌来听听")
        prompt = sessions.calls[0]
        self.assertIn("[声音与唱歌]", prompt)
        self.assertIn("沃雅妮莎", prompt)
        self.assertIn("[唱歌请求]", prompt)
        self.assertIn("小星星", prompt)

    def test_ability_question_does_not_get_song_hint(self):
        sessions = _Sessions()
        chat = AcpBackedChat("b", sessions, _Cold())
        chat.say("你会唱歌吗")
        prompt = sessions.calls[0]
        self.assertIn("[声音与唱歌]", prompt)
        self.assertNotIn("[唱歌请求]", prompt)
        self.assertIn("小星星", prompt)
        self.assertIn("[[语音]]", prompt)

    def test_parse_event_carries_precondition(self):
        event = {
            "post_type": "message", "message_type": "group",
            "group_id": 263735866, "user_id": 752898652, "self_id": 242649208,
            "message_id": 123, "raw_message": "旧消息",
            "message": [{"type": "text", "data": {"text": "旧消息"}}],
            "sender": {"nickname": "群友"},
            "eel_precondition": "进程挂了，这段时间没回消息。",
        }
        incoming = parse_event(event)
        self.assertIsNotNone(incoming)
        self.assertEqual(incoming.precondition, "进程挂了，这段时间没回消息。")

    def test_prompt_includes_precondition(self):
        sessions = _Sessions()
        chat = AcpBackedChat("b", sessions, _Cold())
        incoming = Incoming(
            scope="group", peer_id=263735866, user_id=752898652,
            text="旧消息", message_id=123, self_id=242649208,
            sender_name="群友",
            segments=[{"type": "text", "data": {"text": "旧消息"}}],
            precondition="进程挂了，这段时间没回消息。")
        chat.say(incoming)
        prompt = sessions.calls[0]
        self.assertIn("[前置条件]", prompt)
        self.assertIn("进程挂了", prompt)


if __name__ == "__main__":
    unittest.main()
