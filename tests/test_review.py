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


if __name__ == "__main__":
    unittest.main()
