import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.inbox_wal import InboxWAL  # noqa: E402
from eel.onebot import Bot  # noqa: E402


class FakeClient:
    def __init__(self):
        self.sent = []

    def send(self, incoming, text):
        self.sent.append(text)
        return True


class FakeSession:
    def __init__(self, reply="ok", error=None, on_say=None):
        self.reply = reply
        self.error = error
        self.on_say = on_say

    def say(self, incoming):
        if self.on_say is not None:
            self.on_say()
        if self.error is not None:
            raise self.error
        return {"reply": self.reply}


def group_event(mid=1, text="你好"):
    return {"post_type": "message", "message_type": "group",
            "group_id": 900, "user_id": 42, "self_id": 1,
            "message_id": mid, "raw_message": text,
            "sender": {"nickname": "甲"},
            "message": [{"type": "text", "data": {"text": text}}]}


class TestInboxWAL(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "inbox-wal.jsonl"
        self.wal = InboxWAL(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_append_pending_ack_clears(self):
        self.wal.append("g:1", {"post_type": "message", "n": 1})
        self.wal.append("g:2", {"post_type": "message", "n": 2})
        self.assertEqual([x["id"] for x in self.wal.pending()], ["g:1", "g:2"])
        self.wal.ack("g:1")
        self.assertEqual([x["id"] for x in self.wal.pending()], ["g:2"])
        self.wal.ack("g:2")
        self.assertEqual(self.wal.pending(), [])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "")

    def test_corrupt_lines_ignored(self):
        self.path.write_text('{"id": "g:1", "event": {"x": 1}}\nnot json\n',
                             encoding="utf-8")
        self.assertEqual(len(self.wal.pending()), 1)

    def test_count(self):
        self.wal.append("g:1", {})
        self.assertEqual(self.wal.count(), 1)
        self.wal.clear()
        self.assertEqual(self.wal.count(), 0)


class TestBotWal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.wal = InboxWAL(self.tmp / "inbox-wal.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _bot(self, session):
        return Bot(FakeClient(), lambda inc: session,
                   allowlist=AllowList(groups={900}),
                   send_mode="always", wal=self.wal)

    def test_backup_before_agent_then_acked(self):
        seen_pending = []
        session = FakeSession("在呢",
                              on_say=lambda: seen_pending.append(
                                  self.wal.count()))
        bot = self._bot(session)
        out = bot.handle(group_event())
        self.assertTrue(out.get("ok"))
        self.assertEqual(seen_pending, [1],
                         "调用 Agent 之前消息必须已经写进 WAL")
        self.assertEqual(self.wal.pending(), [],
                         "Agent 记忆落盘后 WAL 条目应被清掉")

    def test_failed_turn_keeps_backup(self):
        bot = self._bot(FakeSession(error=RuntimeError("boom")))
        bot.handle(group_event())
        self.assertEqual(self.wal.count(), 1,
                         "内部错误不算记忆落盘，备份要留着")

    def test_replay_acks(self):
        event = group_event(mid=77)
        self.wal.append("group:900:77", event)
        calls = []
        session = FakeSession("补回", on_say=lambda: calls.append(1))
        bot = self._bot(session)
        out = bot.handle(event, replay=True)
        self.assertTrue(out.get("ok"))
        self.assertEqual(calls, [1])
        self.assertEqual(self.wal.pending(), [])

    def test_non_message_not_journaled(self):
        bot = self._bot(FakeSession())
        bot.handle({"post_type": "meta_event", "meta_event_type": "heartbeat"})
        self.assertEqual(self.wal.pending(), [])


if __name__ == "__main__":
    unittest.main()
