import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.onebot import Bot  # noqa: E402
from eel.qqtext import render_segments  # noqa: E402
from eel.voice import (  # noqa: E402
    clean_transcript, take_voice_marker, tts_text,
)


class FakeClient:
    def __init__(self, record_path):
        self.record_path = str(record_path)
        self.sent_segments = []
        self.sent_text = []
        self.sends = []

    def send(self, incoming, text):
        self.sent_text.append(text)
        return True

    def send_segments(self, incoming, segments):
        self.sent_segments.append(segments)
        return {"status": "ok"}

    def get_record(self, file, out_format="wav"):
        return {"status": "ok",
                "data": {"file": self.record_path}}


class FakeSpeech:
    def __init__(self, tmp):
        self.tmp = Path(tmp)
        self.spoken = []
        self.transcribed = []
        self.voice_wav = self.tmp / "reply.wav"
        self.voice_wav.write_bytes(b"RIFF0000WAVE")

    def transcribe(self, wav):
        self.transcribed.append(Path(wav))
        return "你好"

    def synthesize(self, text, out_dir=None):
        self.spoken.append(text)
        return self.voice_wav


class RecordingSession:
    def __init__(self, reply):
        self.reply = reply
        self.incomings = []

    def say(self, incoming):
        self.incomings.append(incoming)
        return {"reply": self.reply}


def voice_event(mid=1):
    return {"post_type": "message", "message_type": "group",
            "group_id": 900, "user_id": 42, "self_id": 1,
            "message_id": mid,
            "sender": {"nickname": "甲"},
            "message": [{"type": "record",
                         "data": {"file": "abc-voice-id", "url": "x"}}]}


def text_event(mid=2, text="在吗"):
    return {"post_type": "message", "message_type": "group",
            "group_id": 900, "user_id": 42, "self_id": 1,
            "message_id": mid,
            "sender": {"nickname": "甲"},
            "message": [{"type": "text", "data": {"text": text}}]}


class TestVoiceIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.record = self.tmp / "in.wav"
        self.record.write_bytes(b"RIFF0000WAVE")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _bot(self, reply, voice_reply=True, voice_max_chars=160):
        client = FakeClient(self.record)
        speech = FakeSpeech(self.tmp)
        session = RecordingSession(reply)
        bot = Bot(client, lambda inc: session,
                  allowlist=AllowList(groups={900}),
                  send_mode="never", speech=speech,
                  voice_reply=voice_reply,
                  voice_max_chars=voice_max_chars,
                  media_dir=self.tmp)
        return bot, client, speech, session

    def test_voice_only_transcribed_and_replied_with_voice(self):
        bot, client, speech, session = self._bot("在的")
        result = bot.handle(voice_event())
        incoming = session.incomings[0]
        self.assertTrue(incoming.voice_only)
        self.assertEqual(incoming.text, "你好",
                         "Memory/policy/gate 应该看到转写文本，而不是原始 CQ")
        self.assertTrue(speech.transcribed, "应该调用转写")
        self.assertTrue(speech.spoken, "应该调用 TTS")
        self.assertEqual(len(client.sent_segments), 1,
                         "语音回复应直接发送 record 段")
        self.assertEqual(client.sent_text, [])
        self.assertTrue(result.get("voice"))
        self.assertNotIn("reply", result,
                         "HTTP 响应不能带 reply，否则 quick-reply 还会再发一条文本")

    def test_long_reply_falls_back_to_text(self):
        bot, client, speech, session = self._bot("这是一个很长的回复用来测试回退",
                                                  voice_max_chars=5)
        result = bot.handle(voice_event())
        self.assertEqual(client.sent_segments, [])
        self.assertEqual(result.get("reply"), "这是一个很长的回复用来测试回退")
        self.assertEqual(len(client.sent_text), 0, "send never 时桥不自己发文本")

    def test_voice_reply_disabled_stays_text(self):
        bot, client, speech, session = self._bot("在的", voice_reply=False)
        result = bot.handle(voice_event())
        self.assertEqual(client.sent_segments, [])
        self.assertEqual(result.get("reply"), "在的")

    def test_agent_can_choose_voice_on_text_message(self):
        bot, client, speech, session = self._bot("[[语音]]在呢，怎么了")
        result = bot.handle(text_event(text="在吗"))
        self.assertTrue(speech.spoken, "Agent 标记后应该调用 TTS")
        self.assertEqual(speech.spoken[0], "在呢，怎么了")
        self.assertEqual(len(client.sent_segments), 1,
                         "应该直接发一条 record")
        self.assertEqual(client.sent_text, [])
        self.assertTrue(result.get("voice"))
        self.assertNotIn("reply", result,
                         "语音回复不能再带文本 quick-reply")

    def test_voice_marker_falls_back_to_text_without_marker(self):
        bot, client, speech, session = self._bot(
            "[[语音]]这是一条太长的回复", voice_max_chars=5)
        result = bot.handle(text_event(text="说点长的"))
        self.assertEqual(client.sent_segments, [])
        self.assertEqual(result.get("reply"), "这是一条太长的回复")
        self.assertNotIn("[[语音]]", result.get("reply", ""))

    def test_voice_marker_disabled_sends_clean_text(self):
        bot, client, speech, session = self._bot(
            "[[语音]]在的", voice_reply=False)
        result = bot.handle(text_event(text="在吗"))
        self.assertEqual(client.sent_segments, [])
        self.assertEqual(result.get("reply"), "在的")

    def test_take_voice_marker(self):
        self.assertEqual(take_voice_marker("[[语音]]在呢")[0], "在呢")
        self.assertTrue(take_voice_marker("[[向语音]]在呢")[1])
        self.assertEqual(take_voice_marker("正常回复")[0], "正常回复")
        self.assertFalse(take_voice_marker("正常回复")[1])

    def test_tts_text_strips_markup_and_caps(self):
        cleaned = tts_text("**好的**，链接 https://example.com/x 已收到")
        self.assertNotIn("**", cleaned)
        self.assertNotIn("http", cleaned)
        self.assertEqual(tts_text("字" * 10, max_chars=5), "")
        self.assertTrue(tts_text("短一点", max_chars=10))

    def test_record_segment_label(self):
        text = render_segments([{"type": "record", "data": {"file": "x"}}])
        self.assertEqual(text, "[语音]")

    def test_clean_transcript_drops_special_tokens(self):
        self.assertEqual(clean_transcript("今天<sil>货<sil>"), "今天 货")
        self.assertEqual(clean_transcript("  <UNK> 在吗  "), "在吗")


if __name__ == "__main__":
    unittest.main()
