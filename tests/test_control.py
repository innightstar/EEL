import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.control import (  # noqa: E402
    ControlConfig,
    LoopController,
    checkpoint,
    rollback,
)


class TestLearningRate(unittest.TestCase):
    def test_quality_deficit_runs_at_full_speed(self):
        c = LoopController()
        ctl = c.observe(quality=0.0, area=4057.5, round_index=0)
        self.assertEqual(ctl.lr, 1.0)
        self.assertFalse(ctl.escalate)
        self.assertIn("补能力", ctl.reason)

    def test_first_success_is_the_compression_start_not_a_gain(self):
        """刚达标那一步是压缩起点，不该被算成"改善巨大然后停手"。"""
        c = LoopController()
        c.observe(0.0, 4057.5, 0)
        ctl = c.observe(1.0, 1773.0, 1)
        self.assertEqual(ctl.lr, 1.0)
        self.assertEqual(ctl.gain, 0.0)

    def test_big_gain_keeps_full_speed(self):
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        ctl = c.observe(1.0, 1700, 2)      # 15% 改善
        self.assertEqual(ctl.lr, 1.0)

    def test_gain_shrinking_lowers_lr(self):
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        c.observe(1.0, 1900, 2)            # 5%
        ctl = c.observe(1.0, 1880, 3)      # 1.05% → 低于目标改善
        self.assertLess(ctl.lr, 0.5)

    def test_boost_applies_only_to_first_rounds(self):
        c = LoopController(ControlConfig(boost=2.0, boost_rounds=2))
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        early = c.observe(1.0, 1900, 2)     # 5% 改善，仍在 boost 窗口
        later = c.observe(1.0, 1890, 9)     # 0.5%
        self.assertEqual(early.lr, 1.0)     # 1.0*2 被裁到上限
        self.assertLess(later.lr, early.lr)


class TestDeadbandAndReview(unittest.TestCase):
    def test_deadband_stops_action(self):
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        c.observe(1.0, 1990, 2)
        ctl = c.observe(1.0, 1988, 3)      # 0.1% 改善 → 死区
        self.assertEqual(ctl.lr, 0.0)
        self.assertGreater(ctl.stopped_rounds, 0)

    def test_integral_accumulates_while_stuck(self):
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        c.observe(1.0, 1990, 2)
        a = c.observe(1.0, 1989, 3)
        b = c.observe(1.0, 1989, 4)
        self.assertGreater(b.integral, a.integral)

    def test_review_triggers_after_a_few_stuck_rounds(self):
        """不是"一进死区就请人"——要攒到阈值。"""
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        c.observe(1.0, 1900, 2)
        first = c.observe(1.0, 1899, 3)
        self.assertFalse(first.escalate, "第一轮进死区不该马上请人")
        rounds = 1
        ctl = first
        while not ctl.escalate and rounds < 10:
            ctl = c.observe(1.0, 1899, 3 + rounds)
            rounds += 1
        self.assertTrue(ctl.escalate)
        self.assertLessEqual(rounds, 5, "不应该拖太久")

    def test_real_improvement_resets_integral(self):
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        c.observe(1.0, 1999, 2)
        c.observe(1.0, 1999, 3)            # 进死区，积分上升
        self.assertGreater(c.integral, 0)
        c.observe(1.0, 1700, 4)            # 大幅改善
        self.assertEqual(c.integral, 0.0)

    def test_lr_never_exceeds_bounds(self):
        c = LoopController()
        c.observe(0.0, 4000, 0)
        c.observe(1.0, 2000, 1)
        for i in range(2, 8):
            ctl = c.observe(1.0, 2000 - i * 300, i)
            self.assertGreaterEqual(ctl.lr, 0.0)
            self.assertLessEqual(ctl.lr, 1.0)


class TestCheckpointRollback(unittest.TestCase):
    """git 保底回滚：每个被接受的改动都留一次提交。"""

    def setUp(self):
        from eel.model import Action, Asset, AssetKind, AssetSet, Rationale

        self.tmp = Path(tempfile.mkdtemp())
        self.store = self._store()
        self.make = lambda name: Asset(
            id=name, kind=AssetKind.FLOW,
            why=Rationale(claim="c", evidence=["t"]),
            action=Action("noop"), writes=["x"])

    def _store(self):
        from eel.store import AssetStore

        store = AssetStore(self.tmp)
        store.init()
        return store

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_checkpoint_commits_and_head_changes(self):
        from eel.model import AssetSet

        assets = AssetSet(assets={"a": self.make("a")}, roots=["a"])
        first = checkpoint(self.store, assets, "round 0")
        self.assertTrue(first)
        assets2 = AssetSet(assets={"a": self.make("a"), "b": self.make("b")},
                           roots=["a"])
        second = checkpoint(self.store, assets2, "round 1")
        self.assertNotEqual(first, second)

    def test_rollback_restores_previous_state(self):
        from eel.model import AssetSet

        assets = AssetSet(assets={"a": self.make("a")}, roots=["a"])
        first = checkpoint(self.store, assets, "round 0")
        assets2 = AssetSet(assets={"a": self.make("a"), "b": self.make("b")},
                           roots=["a"])
        checkpoint(self.store, assets2, "round 1")
        restored = rollback(self.store, first)
        self.assertIn("a", restored.assets)
        self.assertNotIn("b", restored.assets)


if __name__ == "__main__":
    unittest.main()
