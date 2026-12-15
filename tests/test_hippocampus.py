import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import db as dbmod  # noqa: E402
from eel.hippocampus import Hippocampus  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "memory"
        self.db_path = self.tmp / "memory.db"
        self.store = MemoryStore(self.root, db_path=self.db_path)
        self.store.add({"kind": "fact", "key": "fact/夜航/语言",
                        "name": "夜航", "value": "「夜航」项目使用 Rust 语言",
                        "confidence": 0.9}, "private-1")
        self.store.add({"kind": "entity", "key": "topic/夜航",
                        "name": "夜航", "value": "用户的项目叫「夜航」",
                        "confidence": 0.9}, "private-1")
        self.store.add({"kind": "preference", "key": "pref/称呼",
                        "value": "不要叫主人，叫鱼片", "confidence": 0.9},
                       "private-1")
        self.hc = Hippocampus(db_path=self.db_path, memory_root=self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestRecall(Base):
    def test_returns_relevant_entries(self):
        result = self.hc.recall("private-1", ["项目名称"])
        self.assertTrue(result.hits)
        self.assertTrue(any("夜航" in hit.value for hit in result.hits))

    def test_groups_by_need(self):
        result = self.hc.recall("private-1", ["项目名称", "称呼"])
        grouped = result.by_need()
        self.assertIn("项目名称", grouped)
        self.assertIn("称呼", grouped)

    def test_unmet_reported(self):
        result = self.hc.recall("private-1", ["项目名称", "他家的猫叫什么"])
        self.assertIn("他家的猫叫什么", result.unmet)

    def test_render_marks_unmet(self):
        result = self.hc.recall("private-1", ["他家的猫叫什么"])
        self.assertIn("没有找到", result.render())

    def test_kind_filter(self):
        result = self.hc.recall("private-1", ["称呼"], kinds=["preference"])
        self.assertTrue(all(hit.kind == "preference" for hit in result.hits))

    def test_min_confidence_filter(self):
        result = self.hc.recall("private-1", ["项目名称"],
                                min_confidence=0.99)
        self.assertEqual(result.hits, [])

    def test_limit(self):
        result = self.hc.recall("private-1", ["项目名称"], limit=1)
        self.assertLessEqual(len([h for h in result.hits
                                  if h.need == "项目名称"]), 1)

    def test_no_needs_returns_empty(self):
        result = self.hc.recall("private-1", [])
        self.assertEqual((result.hits, result.unmet), ([], []))

    def test_scope_isolation(self):
        result = self.hc.recall("other-scope", ["项目名称"])
        self.assertEqual(result.hits, [])

    def test_works_without_index(self):
        """索引不存在时退回 JSONL 的相似度检索，不能罢工。"""
        hc = Hippocampus(db_path=self.tmp / "nope.db", memory_root=self.root)
        result = hc.recall("private-1", ["项目名称"])
        self.assertTrue(result.hits)

    def test_dedupes_across_needs(self):
        result = self.hc.recall("private-1", ["项目名称", "夜航"])
        pairs = [(hit.need, hit.id) for hit in result.hits]
        self.assertEqual(len(pairs), len(set(pairs)))


class TestRemember(Base):
    def test_remember_writes(self):
        memory, errors = self.hc.remember("private-1", "fact",
                                          "fact/新事实", "这是一条新记忆")
        self.assertEqual(errors, [])
        self.assertIsNotNone(memory)
        self.assertEqual(len(self.store.active("private-1")), 4)

    def test_remember_rejects_invalid_kind(self):
        memory, errors = self.hc.remember("private-1", "乱写", "k", "v")
        self.assertIsNone(memory)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
