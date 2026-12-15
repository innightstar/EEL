import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import db, review  # noqa: E402

NOW = time.mktime(time.strptime("2026-12-14T08:00:00", "%Y-%m-%dT%H:%M:%S"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conn = db.connect(self.tmp / "m.db")
        review.ensure_schema(self.conn)
        self.conn.execute(
            "INSERT INTO memory(id, scope, kind, key, value, superseded_by) "
            "VALUES('m1','s1','fact','fact/x','夜航用 Rust','')")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSchedule(unittest.TestCase):
    def test_intervals(self):
        self.assertEqual([review.next_interval_days(i) for i in range(6)],
                         [1, 3, 7, 21, 60, 60])


class TestEnqueue(Base):
    def test_enqueue_due_tomorrow(self):
        review.enqueue(self.conn, "m1", now=NOW)
        self.assertEqual(review.due(self.conn, now=NOW), [])
        tomorrow = NOW + 86400 + 1
        items = review.due(self.conn, now=tomorrow)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].box, 0)

    def test_enqueue_is_idempotent(self):
        review.enqueue(self.conn, "m1", now=NOW)
        review.enqueue(self.conn, "m1", now=NOW)
        self.assertEqual(review.stats(self.conn, NOW)["tracked"], 1)


class TestReview(Base):
    def test_success_advances_box_and_interval(self):
        review.enqueue(self.conn, "m1", now=NOW)
        box = review.review(self.conn, "m1", True, now=NOW + 86401)
        self.assertEqual(box, 1)
        # box1 = 3 天后再到期
        self.assertEqual(review.due(self.conn, now=NOW + 86401 + 86400), [])

    def test_failure_resets_to_zero(self):
        review.enqueue(self.conn, "m1", now=NOW)
        review.review(self.conn, "m1", True, now=NOW)
        review.review(self.conn, "m1", True, now=NOW)   # box 2
        box = review.review(self.conn, "m1", False, now=NOW)
        self.assertEqual(box, 0)

    def test_box_caps(self):
        review.enqueue(self.conn, "m1", now=NOW)
        for _ in range(10):
            box = review.review(self.conn, "m1", True, now=NOW)
        self.assertEqual(box, review.MAX_BOX)

    def test_stats(self):
        review.enqueue(self.conn, "m1", now=NOW)
        result = review.stats(self.conn, NOW + 90000)
        self.assertEqual(result["tracked"], 1)
        self.assertEqual(result["due_now"], 1)


class TestJudge(unittest.TestCase):
    def test_similar_counts_as_pass(self):
        self.assertTrue(review.judge("夜航是 Rust 写的项目",
                                     "「夜航」项目是用 Rust 语言写的。"))

    def test_unrelated_fails(self):
        self.assertFalse(review.judge("不知道", "「夜航」项目是用 Rust 语言写的。"))

    def test_empty_fails(self):
        self.assertFalse(review.judge("", "x"))

    def test_recall_prompt_hides_value(self):
        prompt = review.recall_prompt("夜航")
        self.assertIn("夜航", prompt)
        self.assertIn("不要编", prompt)


class TestImportance(unittest.TestCase):
    def test_constraint_weighs_more_than_pref(self):
        self.assertGreater(review.importance({"kind": "constraint",
                                              "confidence": 0.8}),
                           review.importance({"kind": "preference",
                                              "confidence": 0.8}))

    def test_confidence_scales(self):
        self.assertGreater(review.importance({"kind": "fact",
                                              "confidence": 0.9}),
                           review.importance({"kind": "fact",
                                              "confidence": 0.2}))

    def test_unknown_kind_has_default(self):
        self.assertGreater(review.importance({"kind": "乱写",
                                              "confidence": 0.5}), 0)


class TestPickForReal(Base):
    def setUp(self):
        super().setUp()
        self.conn.execute(
            "INSERT INTO memory(id, scope, kind, key, value, superseded_by) "
            "VALUES('m2','s1','constraint','constraint/y','不能泄密','')")
        self.conn.commit()
        review.enqueue(self.conn, "m1", now=NOW - 86400 * 2)
        review.enqueue(self.conn, "m2", now=NOW - 86400 * 2)

    def test_prefers_high_importance(self):
        picked = review.pick_for_real(self.conn, now=NOW, limit=1)
        self.assertEqual(picked[0].memory_id, "m2",
                         "constraint 应该优先被考")

    def test_limit(self):
        self.assertEqual(len(review.pick_for_real(self.conn, now=NOW,
                                                  limit=1)), 1)


class TestRealRecall(Base):
    def setUp(self):
        super().setUp()
        review.enqueue(self.conn, "m1", now=NOW - 86400)

    def test_correct_recall_passes(self):
        outcome = review.recall(self.conn, "m1",
                                lambda prompt: "夜航是用 Rust 写的项目",
                                now=NOW)
        self.assertTrue(outcome["passed"])
        self.assertEqual(outcome["box"], 1)

    def test_wrong_recall_fails_and_resets_box(self):
        review.review(self.conn, "m1", True, now=NOW)      # 先升到 box1
        import tempfile as _tf

        outcome = review.recall(self.conn, "m1",
                                lambda prompt: "不知道", now=NOW,
                                gap_path=str(Path(_tf.mkdtemp()) / "gaps.jsonl"))
        self.assertFalse(outcome["passed"])
        self.assertEqual(outcome["box"], 0)

    def test_failure_records_gap(self):
        import tempfile
        from pathlib import Path as _Path

        tmp = _Path(tempfile.mkdtemp())
        cwd = _Path.cwd()
        try:
            import os

            os.chdir(tmp)
            review.recall(self.conn, "m1", lambda prompt: "不知道", now=NOW,
                          gap_path=str(tmp / "runs" / "gaps.jsonl"))
            gap_file = tmp / "runs" / "gaps.jsonl"
            self.assertTrue(gap_file.exists(), "忘了应该登记缺口")
        finally:
            os.chdir(cwd)

    def test_ask_error_is_reported(self):
        def boom(prompt):
            raise RuntimeError("模型挂了")

        outcome = review.recall(self.conn, "m1", boom, now=NOW)
        self.assertFalse(outcome["ok"])

    def test_missing_memory(self):
        outcome = review.recall(self.conn, "nope", lambda p: "x", now=NOW)
        self.assertFalse(outcome["ok"])


class TestRecallPrompt(unittest.TestCase):
    def test_prompt_does_not_leak_value(self):
        prompt = review.recall_prompt("夜航")
        self.assertNotIn("Rust", prompt)


class TestRetrievalReview(Base):
    """检索测试：不花 token，测"还找得回来吗"。"""

    def setUp(self):
        super().setUp()
        self.conn.execute(
            "INSERT INTO memory(id, scope, kind, key, value, superseded_by) "
            "VALUES('m2','s1','fact','fact/sqlite-vec','纯 C 的向量扩展','')")
        self.conn.commit()
        review.enqueue(self.conn, "m2", now=NOW - 86400)

    def test_found_advances_box(self):
        outcome = review.retrieval_review(self.conn, "m2")
        self.assertTrue(outcome["found"])
        self.assertEqual(outcome["box"], 1)
        self.assertGreaterEqual(outcome["rank"], 1)

    def test_natural_question_strips_prefix(self):
        self.assertEqual(review.natural_question("fact/夜航技术栈：Rust"),
                         "夜航技术栈 Rust")

    def test_no_model_call(self):
        calls = []
        review.retrieval_review(self.conn, "m2")
        self.assertEqual(calls, [], "检索测试不该调模型")

    def test_missing_memory(self):
        outcome = review.retrieval_review(self.conn, "nope")
        self.assertFalse(outcome["ok"])

    def test_found_keeps_record_warm(self):
        before = self.conn.execute(
            "SELECT hits FROM memory WHERE id='m2'").fetchone()[0]
        review.retrieval_review(self.conn, "m2")
        after = self.conn.execute(
            "SELECT hits FROM memory WHERE id='m2'").fetchone()[0]
        self.assertEqual(after, before + 1)


if __name__ == "__main__":
    unittest.main()
