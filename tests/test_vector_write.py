import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import db  # noqa: E402
from eel.embed import ensure_vectors  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402


class FakeEmbedder:
    dim = 4

    def encode(self, texts, query=False, batch_size=16):
        rows = []
        for text in texts:
            if ("回答" in str(text) or "最短" in str(text) or "回话" in str(text)):
                rows.append([1.0, 0, 0, 0])
            elif "电费" in str(text):
                rows.append([0, 1.0, 0, 0])
            else:
                rows.append([0, 0, 0, 1.0])
        return np.array(rows, dtype=np.float32)

    def encode_one(self, text, query=False):
        return self.encode([text], query=query)[0]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "memory",
                                 db_path=self.tmp / "memory.db",
                                 embedder=FakeEmbedder())
        self.store.add({"kind": "preference", "key": "回答长度控制规则",
                        "value": "问句里没有详细词时给最短回答",
                        "confidence": 0.9}, "s1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestWriteThrough(Base):
    def test_add_creates_vector_immediately(self):
        conn = db.connect(self.tmp / "memory.db")
        count = conn.execute(
            "SELECT COUNT(*) FROM memory_vec").fetchone()[0]
        self.assertEqual(count, 1, "新写入的记忆应该马上有向量")

    def test_no_rebuild_needed(self):
        second, _ = self.store.add({
            "kind": "fact", "key": "电费", "value": "电费由文杰承担"},
            "s1")
        conn = db.connect(self.tmp / "memory.db")
        ids = {row[0] for row in conn.execute(
            "SELECT id FROM memory_vec")}
        self.assertIn(second.id, ids)


class TestEnsureVectors(Base):
    def test_backfills_missing(self):
        # 模拟"没写穿"的旧数据：删掉向量
        conn = db.connect(self.tmp / "memory.db")
        conn.execute("DELETE FROM memory_vec")
        conn.commit()
        added = ensure_vectors(conn, FakeEmbedder())
        self.assertEqual(added, 1)

    def test_is_idempotent(self):
        conn = db.connect(self.tmp / "memory.db")
        self.assertEqual(ensure_vectors(conn, FakeEmbedder()), 0)

    def test_skips_superseded(self):
        conn = db.connect(self.tmp / "memory.db")
        conn.execute("UPDATE memory SET superseded_by='x'")
        conn.execute("DELETE FROM memory_vec")
        conn.commit()
        self.assertEqual(ensure_vectors(conn, FakeEmbedder()), 0)


class TestSearchUsesVectors(Base):
    def test_paraphrase_found(self):
        """「他希望你回话有多长」和「回答长度控制规则」没有字面重合。"""
        self.store.add({"kind": "fact", "key": "电费",
                        "value": "电费由文杰承担"}, "s1")
        items = self.store.search("s1", "他希望你回话有多长", k=1)
        self.assertTrue(items)
        self.assertIn("回答", items[0].key)

    def test_falls_back_without_embedder(self):
        store = MemoryStore(self.tmp / "memory2")
        store.add({"kind": "fact", "key": "电费", "value": "电费由文杰承担"},
                  "s1")
        items = store.search("s1", "电费", k=1)
        self.assertEqual(len(items), 1)


if __name__ == "__main__":
    unittest.main()
