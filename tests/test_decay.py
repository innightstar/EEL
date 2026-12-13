import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import db  # noqa: E402
from eel.decay import (  # noqa: E402
    THRESHOLDS,
    DecayConfig,
    apply_plan,
    classify,
    days_since,
    make_plan,
    strength,
    touch,
)

NOW = time.mktime(time.strptime("2026-12-13T23:00:00", "%Y-%m-%dT%H:%M:%S"))


def stamp(days_ago: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S",
                         time.localtime(NOW - days_ago * 86400))


def rec(mid="m1", kind="fact", confidence=0.9, idle_days=0.0, hits=0,
        pinned=False) -> dict:
    return {"id": mid, "kind": kind, "confidence": confidence,
            "created_at": stamp(idle_days), "last_access_at": stamp(idle_days),
            "hits": hits, "pinned": pinned, "value": "x", "key": "k"}


class TestDays(unittest.TestCase):
    def test_zero_for_empty(self):
        self.assertEqual(days_since("", NOW), 0.0)

    def test_measures(self):
        self.assertAlmostEqual(days_since(stamp(10), NOW), 10, delta=0.1)

    def test_bad_format_is_zero(self):
        self.assertEqual(days_since("昨天", NOW), 0.0)


class TestStrength(unittest.TestCase):
    def setUp(self):
        self.config = DecayConfig(half_life_days=30)

    def test_fresh_is_high(self):
        self.assertGreater(strength(rec(), self.config, NOW), 0.8)

    def test_old_decays(self):
        old = strength(rec(idle_days=90), self.config, NOW)
        self.assertLess(old, 0.2)

    def test_hits_reinforce(self):
        plain = strength(rec(idle_days=30), self.config, NOW)
        repeated = strength(rec(idle_days=30, hits=20), self.config, NOW)
        self.assertGreater(repeated, plain)

    def test_confidence_scales(self):
        low = strength(rec(confidence=0.3), self.config, NOW)
        high = strength(rec(confidence=1.0), self.config, NOW)
        self.assertGreater(high, low)


class TestClassify(unittest.TestCase):
    def setUp(self):
        self.config = DecayConfig(half_life_days=30, archive_after_days=120)

    def test_fresh_is_hot(self):
        self.assertEqual(classify(rec(), self.config, NOW), "hot")

    def test_old_is_warm_or_cold(self):
        self.assertIn(classify(rec(idle_days=60), self.config, NOW),
                      ("warm", "cold"))

    def test_very_old_is_archive(self):
        self.assertEqual(classify(rec(idle_days=200), self.config, NOW),
                         "archive")

    def test_constraint_never_decays(self):
        old = rec(kind="constraint", idle_days=400, confidence=0.4)
        self.assertEqual(classify(old, self.config, NOW), "hot")

    def test_pinned_never_decays(self):
        self.assertEqual(classify(rec(idle_days=400, pinned=True),
                                  self.config, NOW), "hot")

    def test_hits_keep_it_warm(self):
        hot = classify(rec(idle_days=60, hits=50), self.config, NOW)
        plain = classify(rec(idle_days=60), self.config, NOW)
        self.assertIn(hot, ("hot", "warm"))
        self.assertNotEqual(hot, "archive")


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.config = DecayConfig()

    def test_detects_downgrade(self):
        plan = make_plan([rec(idle_days=200)], self.config,
                         {"m1": "hot"}, NOW)
        self.assertEqual(len(plan.moves), 1)
        self.assertEqual(plan.moves[0][2], "archive")
        self.assertIn("m1", plan.frozen)

    def test_no_move_when_stable(self):
        plan = make_plan([rec()], self.config, {"m1": "hot"}, NOW)
        self.assertEqual(plan.moves, [])

    def test_render_mentions_counts(self):
        plan = make_plan([rec(idle_days=200)], self.config, {}, NOW)
        self.assertIn("archive", plan.render())


class TestApply(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conn = db.connect(self.tmp / "m.db")
        self.conn.execute(
            "INSERT INTO memory(id, scope, kind, key, value, superseded_by) "
            "VALUES('m1','s1','fact','k','v','')")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_apply_sets_tier(self):
        plan = make_plan([rec(idle_days=200)], DecayConfig(), {"m1": "hot"},
                         NOW)
        changed = apply_plan(self.conn, plan, NOW)
        self.assertEqual(changed, 1)
        row = self.conn.execute("SELECT tier FROM memory WHERE id='m1'"
                                ).fetchone()
        self.assertEqual(row[0], "archive")

    def test_touch_increments_hits(self):
        touch(self.conn, "m1", NOW)
        touch(self.conn, "m1", NOW)
        row = self.conn.execute(
            "SELECT hits, last_access_at FROM memory WHERE id='m1'").fetchone()
        self.assertEqual(row[0], 2)
        self.assertTrue(row[1])

    def test_search_hides_archived(self):
        self.conn.execute("UPDATE memory SET tier='archive' WHERE id='m1'")
        self.conn.commit()
        rows = db.search(self.conn, "v", limit=5)
        self.assertEqual(rows, [])


class TestThresholds(unittest.TestCase):
    def test_ordered(self):
        self.assertGreater(THRESHOLDS["hot"], THRESHOLDS["warm"])
        self.assertGreater(THRESHOLDS["warm"], THRESHOLDS["cold"])


class TestFloor(unittest.TestCase):
    """衰减有下限：再老也不会归零。"""

    def setUp(self):
        self.config = DecayConfig(half_life_days=30, archive_after_days=120,
                                  floor=0.08)

    def test_never_below_floor(self):
        ancient = rec(idle_days=3650, confidence=0.5)
        self.assertGreaterEqual(strength(ancient, self.config, NOW),
                                self.config.floor)

    def test_floor_keeps_retrievable(self):
        old = rec(idle_days=100, confidence=0.9)
        tier = classify(old, self.config, NOW)
        self.assertNotEqual(tier, "archive",
                            "还没到归档期，不该消失")

    def test_archive_needs_both_idle_and_low_raw(self):
        very_old = rec(idle_days=400, confidence=0.5)
        self.assertEqual(classify(very_old, self.config, NOW), "archive")

    def test_low_score_but_recent_is_not_archived(self):
        weak = rec(idle_days=1, confidence=0.05)
        self.assertNotEqual(classify(weak, self.config, NOW), "archive")

    def test_floor_zero_disables_floor(self):
        config = DecayConfig(half_life_days=1, floor=0.0)
        ancient = rec(idle_days=1000, confidence=0.9)
        self.assertLess(strength(ancient, config, NOW), 0.01)


if __name__ == "__main__":
    unittest.main()
