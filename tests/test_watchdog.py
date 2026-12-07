import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.watchdog import (  # noqa: E402
    AREA_LIMIT,
    NO_PROGRESS,
    REPEAT_FAILURE,
    STEP_LIMIT,
    TIME_LIMIT,
    Budget,
    Watchdog,
    failure_summary,
    record_failure,
)
import shutil
import tempfile


class TestBudgets(unittest.TestCase):
    def test_step_limit(self):
        wd = Watchdog(Budget(max_steps=3)).start()
        self.assertIsNone(wd.check({"a": 1}, 2, 10))
        self.assertEqual(wd.check({"a": 2}, 3, 10).reason, STEP_LIMIT)

    def test_area_limit(self):
        wd = Watchdog(Budget(max_area=100)).start()
        self.assertIsNone(wd.check({"a": 1}, 1, 50))
        self.assertEqual(wd.check({"a": 2}, 2, 120).reason, AREA_LIMIT)

    def test_time_limit(self):
        now = [0.0]
        wd = Watchdog(Budget(max_seconds=10), clock=lambda: now[0]).start()
        now[0] = 11.0
        self.assertEqual(wd.check({"a": 1}, 1, 1).reason, TIME_LIMIT)

    def test_disabled_budget_never_fires(self):
        wd = Watchdog(Budget(max_steps=None, max_area=None, max_seconds=None,
                             max_idle=None)).start()
        for i in range(50):
            self.assertIsNone(wd.check({"a": i}, i, i))


class TestNoProgress(unittest.TestCase):
    def test_same_handles_counted_as_idle(self):
        wd = Watchdog(Budget(max_idle=3)).start()
        state = {"a": 1, "b": 2}
        self.assertIsNone(wd.check(state, 1, 10))
        self.assertIsNone(wd.check(state, 2, 20))
        self.assertIsNone(wd.check(state, 3, 30))
        stop = wd.check(state, 4, 40)
        self.assertIsNotNone(stop)
        self.assertEqual(stop.reason, NO_PROGRESS)

    def test_new_handle_resets_idle(self):
        wd = Watchdog(Budget(max_idle=2)).start()
        wd.check({"a": 1}, 1, 10)
        wd.check({"a": 1}, 2, 20)
        self.assertIsNone(wd.check({"a": 1, "b": 2}, 3, 30), "新句柄应重置计数")
        self.assertEqual(wd.idle, 0)

    def test_no_progress_is_not_step_limit(self):
        """打转必须报 no_progress，不能等 max_steps 才停——那会白烧预算。"""
        wd = Watchdog(Budget(max_steps=1000, max_idle=3)).start()
        state = {"a": 1}
        stops = [wd.check(state, i, i * 10) for i in range(1, 6)]
        fired = [s for s in stops if s]
        self.assertEqual(fired[0].reason, NO_PROGRESS)


class TestRepeatFailure(unittest.TestCase):
    def test_same_signature_trips_after_limit(self):
        wd = Watchdog(Budget(max_failures=3)).start()
        self.assertIsNone(wd.note_failure("postcondition unmet: raw"))
        self.assertIsNone(wd.note_failure("postcondition unmet: raw"))
        stop = wd.note_failure("postcondition unmet: raw")
        self.assertEqual(stop.reason, REPEAT_FAILURE)

    def test_different_signatures_do_not_trip(self):
        wd = Watchdog(Budget(max_failures=2)).start()
        self.assertIsNone(wd.note_failure("A"))
        self.assertIsNone(wd.note_failure("B"))


class TestFailureLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_record_and_summarise(self):
        path = self.tmp / "failures.jsonl"
        record_failure(path, task_id="t1", reason=NO_PROGRESS, steps=7, area=900)
        record_failure(path, task_id="t2", reason=NO_PROGRESS, steps=9, area=1000)
        record_failure(path, task_id="t3", reason=TIME_LIMIT, steps=3, area=100,
                       detail={"trace": "x.jsonl"})
        summary = failure_summary(path)
        self.assertEqual(summary["n"], 3)
        self.assertEqual(summary["by_reason"][NO_PROGRESS], 2)
        self.assertAlmostEqual(summary["mean_steps"], (7 + 9 + 3) / 3)

    def test_empty_library(self):
        self.assertEqual(failure_summary(self.tmp / "none.jsonl"), {"n": 0})


if __name__ == "__main__":
    unittest.main()
