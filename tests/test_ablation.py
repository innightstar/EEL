import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.ablation import (  # noqa: E402
    NoiseFloor,
    PairedAblation,
    Summary,
    dead_asset_sweep,
    noise_floor,
    paired_ablation,
    verdict,
)
from eel.model import AssetSet  # noqa: E402
from eel.runner import ExploreAgent, Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASK_A = {"id": "task-a", "task_class": "dep-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
TASK_B = {"id": "task-b", "task_class": "cache-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}}
# dep_conflict 只有过松的 route.fix-generic 会匹配 → 误进样本
TASK_C = {"id": "task-c", "task_class": "conflict-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "dep_conflict"}}


def _workdir() -> Path:
    """测试产物放在仓库内（不用系统临时目录：Windows 上 .git 里的只读对象
    会让 TemporaryDirectory 的清理报权限错误）。"""
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / uuid.uuid4().hex[:8]
    d.mkdir()
    return d


class TestRunner(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = Runner(
            self.assets,
            demo_toolbox(),
            agent=ExploreAgent(waste_prob=0.0),
            run_dir=self.workdir / "runs",
            model_version="test",
            asset_set_commit="test",
        )

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_route_reduces_steps(self):
        routed = self.runner.run(TASK_A, seed=0)
        explored = self.runner.run(
            TASK_A,
            disabled=frozenset({"route.repair-missing-dep", "route.fix-generic"}),
            seed=0,
        )
        self.assertTrue(routed.success)
        self.assertTrue(explored.success)
        self.assertEqual(routed.steps, 3)
        self.assertEqual(explored.steps, 4)
        self.assertLess(routed.steps, explored.steps)
        self.assertFalse(routed.deviation)

    def test_loose_precondition_causes_deviation(self):
        res = self.runner.run(TASK_C, seed=0)
        self.assertTrue(res.success)
        self.assertTrue(res.deviation, "过松的入口条件应当产生 deviation 标记")
        self.assertEqual(res.route, "route.fix-generic")

    def test_route_wins_by_specificity(self):
        self.assertEqual(self.runner.run(TASK_A, seed=0).route, "route.repair-missing-dep")
        self.assertEqual(self.runner.run(TASK_B, seed=0).route, "route.repair-cache")


class TestAblation(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = Runner(
            self.assets,
            demo_toolbox(),
            agent=ExploreAgent(waste_prob=0.0),
            run_dir=self.workdir / "runs",
            model_version="test",
            asset_set_commit="test",
        )

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_noise_floor_is_zero_when_fully_routed(self):
        floor = noise_floor(self.runner, TASK_A, repeats=4)
        self.assertEqual(floor.summary.std_steps, 0.0)

    def test_noise_floor_is_positive_when_exploring(self):
        runner = Runner(
            self.assets,
            demo_toolbox(),
            agent=ExploreAgent(waste_prob=0.7),
            run_dir=self.workdir / "runs-noisy",
            model_version="test",
            asset_set_commit="test",
        )
        floor = noise_floor(runner, TASK_C, repeats=8)
        self.assertGreater(floor.summary.std_steps, 0.0)

    def test_load_bearing_asset_is_kept(self):
        floor = noise_floor(self.runner, TASK_A, repeats=4)
        pa = paired_ablation(self.runner, TASK_A, "flow.install", repeats=4)
        action, reason = verdict(pa, floor)
        self.assertEqual(pa.mean_delta_steps, -2.0)
        self.assertLess(pa.mean_delta_area, 0)  # 删掉它更贵
        self.assertEqual(action, "keep")
        self.assertIn("省面积", reason)

    def test_useless_route_goes_cold(self):
        floor = noise_floor(self.runner, TASK_C, repeats=4)
        pa = paired_ablation(self.runner, TASK_C, "route.fix-generic", repeats=4)
        action, _ = verdict(pa, floor)
        self.assertEqual(pa.mean_delta_steps, 1.0)
        self.assertEqual(action, "cold")

    def test_area_below_measurement_floor_is_indistinguishable(self):
        """几个 token 的差异在估算误差内，不能当成真实收益。"""
        floor = noise_floor(self.runner, TASK_A, repeats=4)
        pa = paired_ablation(self.runner, TASK_A, "flow.tests", repeats=4)
        self.assertEqual(pa.mean_delta_steps, 0.0)
        self.assertLess(abs(pa.mean_delta_area), floor.area_tolerance)
        action, reason = verdict(pa, floor)
        self.assertEqual(action, "keep")
        self.assertIn("噪声", reason)

    def test_dead_asset_sweep(self):
        results = self.runner.run_batch([TASK_A, TASK_B], seed0=0)
        sweep = dead_asset_sweep(self.assets, results)
        self.assertIn("route.legacy", sweep["never_matched_routes"])
        self.assertIn("flow.obsolete", sweep["unused_flows"])
        self.assertNotIn("flow.install", sweep["unused_flows"])


class TestVerdictLogic(unittest.TestCase):
    def _pa(self, d_succ: float, d_steps: float) -> PairedAblation:
        base = Summary(4, 1.0, 5.0, 0.0, 1.0)
        abl = Summary(4, 1.0, 5.0, 0.0, 1.0)
        return PairedAblation("a", base, abl, d_steps, d_succ, 4)

    def _floor(self, step_tol: float = 0.0) -> NoiseFloor:
        return NoiseFloor(Summary(4, 1.0, 5.0, step_tol, 1.0), step_tol, 0.0)

    def test_quality_drop_wins_over_cost(self):
        # 质量下降但步数更少：不能拿质量换成本 → keep
        action, _ = verdict(self._pa(d_succ=0.5, d_steps=3.0), self._floor())
        self.assertEqual(action, "keep")

    def test_quality_gain_from_removal_is_revert(self):
        action, _ = verdict(self._pa(d_succ=-0.5, d_steps=0.0), self._floor())
        self.assertEqual(action, "revert")

    def test_cheaper_without_quality_loss_is_cold(self):
        action, _ = verdict(self._pa(d_succ=0.0, d_steps=2.0), self._floor())
        self.assertEqual(action, "cold")

    def test_within_noise_is_keep(self):
        action, _ = verdict(self._pa(d_succ=0.0, d_steps=0.1), self._floor(step_tol=0.5))
        self.assertEqual(action, "keep")


if __name__ == "__main__":
    unittest.main()
