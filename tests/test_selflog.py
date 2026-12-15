import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.memory import MemoryStore  # noqa: E402
from eel.selflog import PREFIX, recent, record, summary  # noqa: E402
from eel.selfstory import SelfStory, build_material, reinforce  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.memory = MemoryStore(self.tmp / "memory")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSelfLog(Base):
    def test_records_activity(self):
        self.assertTrue(record(self.memory, "initiated", "我提了一句周六的事"))
        rows = self.memory.active("self")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].key.startswith(PREFIX))

    def test_ignores_empty_detail(self):
        self.assertFalse(record(self.memory, "initiated", "   "))

    def test_none_memory_is_safe(self):
        self.assertFalse(record(None, "initiated", "x"))

    def test_recent_only_self_activities(self):
        self.memory.add({"kind": "fact", "key": "fact/x", "value": "别的记忆"},
                        "self")
        record(self.memory, "refused", "拒绝了关机")
        rows = recent(self.memory)
        self.assertEqual(len(rows), 1)
        self.assertIn("关机", rows[0]["value"])

    def test_summary_counts_by_action(self):
        record(self.memory, "initiated", "a")
        record(self.memory, "initiated", "b")
        record(self.memory, "refused", "c")
        text = summary(self.memory)
        self.assertIn("主动发言 2 次", text)
        self.assertIn("拒绝 1 次", text)

    def test_summary_empty_when_no_activity(self):
        self.assertEqual(summary(self.memory), "")


class TestReinforce(unittest.TestCase):
    def test_one_off_learned_does_not_become_interest(self):
        story = SelfStory(interests=["哨兵机制"])
        reinforce(story, learned=["sqlite-vec", "sqlite-vss"],
                  topic="sqlite-vec 是什么")
        self.assertEqual(story.interests, ["哨兵机制"],
                         "一次性探索不该写进 interests")

    def test_repeated_topic_becomes_interest(self):
        story = SelfStory(interests=["哨兵机制"])
        reinforce(story, learned=[], topic="sqlite-vec 是什么")
        reinforce(story, learned=[], topic="sqlite-vec 是什么")
        self.assertEqual(story.interests[0], "sqlite-vec是什么")

    def test_counts_persist_in_dict(self):
        story = SelfStory()
        reinforce(story, learned=[], topic="某个主题")
        data = story.to_dict()
        self.assertEqual(data["topic_counts"].get("某个主题"), 1)

    def test_removes_resolved_gap(self):
        story = SelfStory(known_gaps=["星布谷地装没装", "夜航的仓库结构"])
        reinforce(story, learned=["x"], resolved=["星布谷地装没装在哪"])
        self.assertEqual(story.known_gaps, ["夜航的仓库结构"])

    def test_keeps_unresolved_gap(self):
        story = SelfStory(known_gaps=["夜航的仓库结构"])
        reinforce(story, learned=["x"], resolved=["别的事"])
        self.assertEqual(story.known_gaps, ["夜航的仓库结构"])

    def test_caps_promoted_interests(self):
        story = SelfStory(interests=["a", "b", "c", "d"])
        reinforce(story, learned=[], topic="e")
        reinforce(story, learned=[], topic="e")
        self.assertLessEqual(len(story.interests), 4)
        self.assertEqual(story.interests[0], "e")


class TestMaterialIncludesOwnActions(Base):
    def test_own_actions_listed_first(self):
        self.memory.add({"kind": "entity", "key": "self/refused",
                         "value": "拒绝了关机", "confidence": 0.7}, "self")
        rows = [m.to_dict() for m in self.memory.active("self")]
        text = build_material(rows, [])
        self.assertIn("我自己的动作", text)
        self.assertIn("拒绝了关机", text)

    def test_no_own_actions_no_header(self):
        text = build_material([{"kind": "fact", "key": "fact/x",
                                "value": "普通记忆"}], [])
        self.assertNotIn("我自己的动作", text)


if __name__ == "__main__":
    unittest.main()
