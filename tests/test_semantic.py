import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.hippocampus import Hippocampus  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402
from eel.semantic import (  # noqa: E402
    make_expander,
    parse_variants,
    semantic_recall,
)


class TestParseVariants(unittest.TestCase):
    def test_parses_array(self):
        self.assertEqual(parse_variants('["回话长度", "回答长短"]'),
                         ["回话长度", "回答长短"])

    def test_handles_code_fence(self):
        raw = '```json\n["记忆工具", "回忆入口"]\n```'
        self.assertEqual(parse_variants(raw), ["记忆工具", "回忆入口"])

    def test_garbage_returns_empty(self):
        self.assertEqual(parse_variants("我觉得是关于长度的"), [])

    def test_dedupes_and_limits(self):
        raw = '["a", "a", "b", "c", "d", "e", "f"]'
        variants = parse_variants(raw, limit=2)
        self.assertEqual(variants, ["a", "b"])

    def test_long_items_skipped(self):
        raw = '["' + "长" * 100 + '"]'
        self.assertEqual(parse_variants(raw), [])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "memory",
                                 db_path=self.tmp / "memory.db")
        self.store.add({"kind": "constraint", "key": "constraint/长度",
                        "value": "问句里没有详细词时，回答要给最短的版本"},
                       "s1")
        self.store.add({"kind": "fact", "key": "fact/电费",
                        "value": "电费由文杰承担"}, "s1")
        self.hc = Hippocampus(db_path=self.tmp / "memory.db",
                              memory_root=self.tmp / "memory")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSemanticRecall(Base):
    def test_expansion_finds_paraphrase(self):
        def expand(need):
            return ["回答长度", "最短回答", "回话长短"]

        result = semantic_recall(self.hc, "s1", "他希望你回话有多长",
                                 expand)
        self.assertTrue(any("最短" in hit.value for hit in result.hits))

    def test_merges_dedupes(self):
        def expand(need):
            return ["电费", "文杰"]

        result = semantic_recall(self.hc, "s1", "谁出钱", expand)
        ids = [hit.id for hit in result.hits]
        self.assertEqual(len(ids), len(set(ids)))

    def test_expander_failure_falls_back(self):
        def boom(need):
            raise RuntimeError("模型挂了")

        result = semantic_recall(self.hc, "s1", "电费谁出", boom)
        self.assertTrue(result.hits)

    def test_nothing_found_reports_unmet(self):
        result = semantic_recall(self.hc, "s1", "他家的猫叫什么",
                                 lambda need: ["猫", "宠物"])
        self.assertEqual(result.unmet, ["他家的猫叫什么"])

    def test_make_expander_uses_call(self):
        expand = make_expander(lambda prompt: '["a", "b"]')
        self.assertEqual(expand("need"), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
