import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.querylog import QueryLog, Record, decide_next  # noqa: E402
from eel.retrieve import Hit, Query  # noqa: E402


def _hits(*ids):
    return [Hit(asset_id=i, score=1.0 - n * 0.1, why="", cost=10)
            for n, i in enumerate(ids)]


class TestLog(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "q.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_append_and_reload(self):
        log = QueryLog(self.path)
        log.append(Query("sales", text="汇总"), _hits("f.a", "f.b"), chosen="f.a")
        again = QueryLog(self.path)
        self.assertEqual(len(again.rows), 1)
        self.assertEqual(again.rows[0].chosen, "f.a")
        self.assertEqual(again.rows[0].hits[0][0], "f.a")

    def test_text_content_is_not_stored(self):
        """日志里不存查询原文——否则它会变成第二份数据。"""
        log = QueryLog(self.path)
        log.append(Query("sales", text="高度机密的查询内容"), _hits("f.a"))
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("高度机密", raw)
        self.assertIn('"text_len"', raw)

    def test_torn_line_tolerated(self):
        log = QueryLog(self.path)
        log.append(Query("sales"), _hits("f.a"))
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write('{"task_class": "x", "hits": [["f')
        again = QueryLog(self.path)
        self.assertEqual(len(again.rows), 1)

    def test_summary_counts(self):
        log = QueryLog(self.path)
        log.append(Query("sales"), _hits("f.a", "f.b"), chosen="f.a")
        log.append(Query("sales"), _hits("f.a", "f.b"), chosen="f.b")
        log.append(Query("unknown", text="x", strict_phase=False), [])
        s = log.summary()
        self.assertEqual(s["n"], 3)
        self.assertAlmostEqual(s["cold_start_ratio"], 1 / 3)
        self.assertAlmostEqual(s["zero_hit_ratio"], 1 / 3)
        self.assertAlmostEqual(s["top1_used_ratio"], 0.5)

    def test_unused_ratio(self):
        log = QueryLog(self.path)
        log.append(Query("sales"), _hits("f.a", "f.b"), chosen="f.a")
        s = log.summary()
        self.assertAlmostEqual(s["unused_ratio"], 0.5)

    def test_empty_summary(self):
        s = QueryLog(self.path).summary()
        self.assertEqual(s["n"], 0)
        self.assertIn("没有查询记录", QueryLog(self.path).describe())


class TestDecideNext(unittest.TestCase):
    """索引决策必须由负载驱动，不是由偏好驱动。"""

    def test_no_data(self):
        self.assertIn("不做索引决策", decide_next({"n": 0}))

    def test_small_sample_waits(self):
        self.assertIn("样本太少", decide_next({"n": 5}))

    def test_high_zero_hit_points_at_assets_not_index(self):
        text = decide_next({"n": 100, "zero_hit_ratio": 0.5,
                            "cold_start_ratio": 0.1, "top1_used_ratio": 0.9,
                            "unused_ratio": 0.1})
        self.assertIn("补资产", text)

    def test_high_cold_start_justifies_embeddings(self):
        text = decide_next({"n": 100, "zero_hit_ratio": 0.05,
                            "cold_start_ratio": 0.6, "top1_used_ratio": 0.5,
                            "unused_ratio": 0.4})
        self.assertIn("嵌入检索", text)

    def test_high_top1_usage_says_no_vectors(self):
        text = decide_next({"n": 100, "zero_hit_ratio": 0.05,
                            "cold_start_ratio": 0.1, "top1_used_ratio": 0.9,
                            "unused_ratio": 0.5})
        self.assertIn("别上向量", text)

    def test_low_adoption_points_at_loose_filter(self):
        text = decide_next({"n": 100, "zero_hit_ratio": 0.05,
                            "cold_start_ratio": 0.2, "top1_used_ratio": 0.3,
                            "unused_ratio": 0.8})
        self.assertIn("过滤太松", text)


class TestRecordRoundtrip(unittest.TestCase):
    def test_dict_roundtrip(self):
        rec = Record(task_class="t", strict_phase=False, available_n=2,
                     text_len=5, hits=[("f.a", 0.5)], chosen="f.a", outcome="ok")
        again = Record.from_dict(json.loads(json.dumps(rec.to_dict())))
        self.assertEqual(again.hits, [("f.a", 0.5)])
        self.assertFalse(again.strict_phase)


if __name__ == "__main__":
    unittest.main()
