import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import db  # noqa: E402
from eel.embed import build_index, cosine_matrix, load_vectors, save_vectors, search  # noqa: E402
from eel.hippocampus import Hippocampus  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402


class FakeEmbedder:
    """把文本映射成固定的 4 维向量，避免测试依赖真实模型。"""

    dim = 4

    def __init__(self, mapping):
        self.mapping = mapping

    def encode(self, texts, query=False, batch_size=16):
        rows = []
        for text in texts:
            key = next((k for k in self.mapping if k in str(text)), None)
            rows.append(self.mapping.get(key, [0.0, 0.0, 0.0, 1.0]))
        matrix = np.array(rows, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return matrix / np.maximum(norms, 1e-8)

    def encode_one(self, text, query=False):
        return self.encode([text], query=query)[0]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "memory",
                                 db_path=self.tmp / "memory.db")
        self.store.add({"kind": "preference", "key": "回答长度控制规则",
                        "value": "问句里没有详细词时，给最短回答",
                        "confidence": 0.9}, "s1")
        self.store.add({"kind": "fact", "key": "电费",
                        "value": "电费由文杰承担", "confidence": 0.9}, "s1")
        self.conn = db.connect(self.tmp / "memory.db")
        self.embedder = FakeEmbedder({
            "回答": [1, 0, 0, 0], "最短": [1, 0, 0, 0],
            "电费": [0, 1, 0, 0], "文杰": [0, 1, 0, 0],
        })

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestVectors(Base):
    def test_cosine_of_identical(self):
        matrix = np.array([[1.0, 0, 0, 0]], dtype=np.float32)
        self.assertAlmostEqual(float(cosine_matrix(
            np.array([1.0, 0, 0, 0], dtype=np.float32), matrix)[0]), 1.0)

    def test_empty_matrix(self):
        matrix = np.zeros((0, 0), dtype=np.float32)
        self.assertEqual(len(cosine_matrix(
            np.array([1.0, 0, 0, 0], dtype=np.float32), matrix)), 0)


class TestBuildAndSearch(Base):
    def test_build_index(self):
        count = build_index(self.conn, self.embedder)
        self.assertEqual(count, 2)
        ids, matrix = load_vectors(self.conn)
        self.assertEqual(len(ids), 2)
        self.assertEqual(matrix.shape[1], 4)

    def test_search_finds_semantic_neighbor(self):
        build_index(self.conn, self.embedder)
        rows = search(self.conn, self.embedder, "最短", scope="s1",
                      limit=5)
        self.assertTrue(rows)
        self.assertIn("回答", rows[0]["key"])

    def test_scope_filter(self):
        build_index(self.conn, self.embedder)
        self.assertEqual(search(self.conn, self.embedder, "回话",
                                scope="other", limit=5), [])

    def test_search_without_index_returns_empty(self):
        self.assertEqual(search(self.conn, self.embedder, "回话", limit=5),
                         [])


class TestHippocampusVector(Base):
    def test_vector_hits_used(self):
        build_index(self.conn, self.embedder)
        hc = Hippocampus(db_path=self.tmp / "memory.db",
                         memory_root=self.tmp / "memory",
                         embedder=self.embedder)
        result = hc.recall("s1", ["最短"])
        self.assertTrue(any("最短" in hit.value for hit in result.hits))
        self.assertTrue(any(hit.source == "vec" for hit in result.hits))

    def test_without_embedder_uses_keyword(self):
        hc = Hippocampus(db_path=self.tmp / "memory.db",
                         memory_root=self.tmp / "memory")
        result = hc.recall("s1", ["电费"])
        self.assertTrue(result.hits)

    def test_broken_embedder_falls_back(self):
        class Broken:
            dim = 4

            def encode(self, *args, **kwargs):
                raise RuntimeError("模型坏了")

            def encode_one(self, *args, **kwargs):
                raise RuntimeError("模型坏了")

        hc = Hippocampus(db_path=self.tmp / "memory.db",
                         memory_root=self.tmp / "memory", embedder=Broken())
        result = hc.recall("s1", ["电费"])
        self.assertTrue(result.hits, "向量失败应退回关键词检索")


if __name__ == "__main__":
    unittest.main()
