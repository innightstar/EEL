import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.lorebook import KINDS, Entry, Lorebook  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.book = Lorebook(self.tmp / "lore.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestUpsert(Base):
    def test_create(self):
        entry = self.book.upsert("person", "2651208410", name="菲尔摩杰格",
                                 cognition="做 EEL", source="test")
        self.assertEqual(entry.key, "2651208410")
        self.assertEqual(entry.name, "菲尔摩杰格")

    def test_update_merges_attributes(self):
        self.book.upsert("person", "2651208410", name="菲尔摩杰格",
                         attributes={"角色": "群主"})
        entry = self.book.upsert("person", "2651208410",
                                 attributes={"偏好": "简短"})
        self.assertEqual(entry.attributes, {"角色": "群主", "偏好": "简短"})
        self.assertEqual(len(self.book.all()), 1, "同 key 不该产生两条")

    def test_alias_deduped(self):
        self.book.upsert("person", "1", name="甲", aliases=["A", "A"])
        entry = self.book.upsert("person", "1", aliases=["B", "A"])
        self.assertEqual(entry.aliases, ["A", "B"])

    def test_invalid_kind_rejected(self):
        with self.assertRaises(ValueError):
            self.book.upsert("乱写", "1")

    def test_empty_key_rejected(self):
        with self.assertRaises(ValueError):
            self.book.upsert("thing", "  ")

    def test_cognition_is_current_understanding(self):
        self.book.upsert("thing", "夜航", cognition="第一版理解")
        entry = self.book.upsert("thing", "夜航", cognition="第二版理解")
        self.assertEqual(entry.cognition, "第二版理解")

    def test_confidence_clamped(self):
        entry = self.book.upsert("thing", "x", confidence=9)
        self.assertEqual(entry.confidence, 1.0)


class TestPersistence(Base):
    def test_round_trip(self):
        self.book.upsert("person", "2651208410", name="菲尔摩杰格",
                         attributes={"角色": "群主"}, cognition="做 EEL")
        reloaded = Lorebook(self.tmp / "lore.jsonl")
        entry = reloaded.get("2651208410")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.name, "菲尔摩杰格")
        self.assertEqual(entry.attributes["角色"], "群主")

    def test_latest_wins_for_same_id(self):
        self.book.upsert("thing", "夜航", cognition="旧")
        self.book.upsert("thing", "夜航", cognition="新")
        entries = self.book.all()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].cognition, "新")

    def test_corrupt_line_skipped(self):
        path = self.tmp / "lore.jsonl"
        path.write_text("{坏行\n" + json.dumps(
            {"id": "lore-1", "kind": "thing", "key": "k", "name": "n"}) + "\n",
            encoding="utf-8")
        self.assertEqual(len(Lorebook(path).all()), 1)


class TestRelevance(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.book = Lorebook(self.tmp / "lore.jsonl", max_entries=2)
        self.book.upsert("person", "2651208410", name="菲尔摩杰格",
                         aliases=["天火魔龙"], cognition="做 EEL")
        self.book.upsert("thing", "夜航", name="夜航", cognition="Rust 项目")
        self.book.upsert("thing", "一箱奶", name="一箱奶", cognition="牛奶")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_match_by_name(self):
        hits = self.book.relevant("菲尔摩杰格今天说什么了")
        self.assertTrue(any(e.key == "2651208410" for e in hits))

    def test_match_by_alias(self):
        hits = self.book.relevant("天火魔龙在吗")
        self.assertTrue(any(e.key == "2651208410" for e in hits))

    def test_match_by_key(self):
        self.assertTrue(self.book.relevant("2651208410 说过"))

    def test_no_match_returns_empty_block(self):
        self.assertEqual(self.book.render_block("今天天气"), "")

    def test_limit_respected(self):
        block = self.book.render_block("菲尔摩杰格和夜航和一箱奶", limit=2)
        self.assertLessEqual(block.count("- "), 2)

    def test_block_has_header(self):
        block = self.book.render_block("夜航")
        self.assertIn("[设定]", block)
        self.assertIn("Rust 项目", block)


class TestMemoryNameField(unittest.TestCase):
    """QQ 是 key，名字是字段。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "mem")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_name_persisted_separately_from_key(self):
        self.store.add({"kind": "entity", "key": "person/2651208410/称呼",
                        "name": "菲尔摩杰格", "value": "群主",
                        "aliases": ["天火魔龙"]}, "s1")
        memory = self.store.active("s1")[0]
        self.assertEqual(memory.key, "person/2651208410/称呼")
        self.assertEqual(memory.name, "菲尔摩杰格")
        self.assertIn("天火魔龙", memory.aliases)

    def test_legacy_record_without_name_loads(self):
        self.store.add({"kind": "fact", "key": "fact/x", "value": "y"}, "s1")
        memory = self.store.active("s1")[0]
        self.assertEqual(memory.name, "")


if __name__ == "__main__":
    unittest.main()
