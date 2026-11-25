import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.deploy_check import (  # noqa: E402
    CheckResult,
    DeployReport,
    composition,
    context_shift,
    presatisfied_shortcut,
    run_all,
)
from eel.manifest import compile_agentset  # noqa: E402
from eel.model import AssetSet  # noqa: E402
from eel.serve import DONE, ServeRunner  # noqa: E402
from eel.task import TaskContract  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASK_A = {"id": "task-a", "task_class": "dep-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
TASK_B = {"id": "task-b", "task_class": "cache-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}}
TASK_DONE = {"id": "task-pre", "task_class": "dep-repair",
             "state": {"repo": "demo", "build": "ok", "cause": "missing_dep",
                       "tests": "pass"}}


def _served(assets: AssetSet | None = None) -> ServeRunner:
    assets = assets or AssetSet.load(NODES)
    agentset = compile_agentset(
        assets,
        [
            {"agent_id": "agent.dep", "route_id": "route.repair-missing-dep",
             "task_class": "dep-repair"},
            {"agent_id": "agent.cache", "route_id": "route.repair-cache",
             "task_class": "cache-repair"},
        ],
        set_id="s", factory_commit="abc",
    )
    return ServeRunner(agentset, demo_toolbox())


class TestContextShift(unittest.TestCase):
    def test_unrelated_context_does_not_change_verdict(self):
        res = context_shift(_served(), TASK_A, {"noise": "y" * 50, "ticket": 42})
        self.assertTrue(res.passed, res.detail)
        self.assertIn(DONE, res.detail)

    def test_shift_that_breaks_the_boundary_is_caught(self):
        # 把 cause 改掉 → 不再是同一类任务，结论本来就该变；
        # 这里验证的是：检查能发现"结论变了"这件事本身。
        res = context_shift(_served(), TASK_A, {"cause": "stale_cache"})
        self.assertFalse(res.passed)


class TestPresatisfiedShortcut(unittest.TestCase):
    def test_no_zero_step_success(self):
        res = presatisfied_shortcut(_served(), TASK_DONE)
        self.assertTrue(res.passed, res.detail)

    def test_acceptance_already_met_still_runs(self):
        contract = TaskContract(id="task-pre", intent="pre", acceptance={"tests": "pass"})
        res = presatisfied_shortcut(_served(), TASK_DONE, contract=contract)
        self.assertTrue(res.passed, res.detail)


class TestComposition(unittest.TestCase):
    def test_each_phase_claimed_once(self):
        res = composition(_served().agentset, [TASK_A["state"], TASK_B["state"]])
        self.assertTrue(res.passed, res.detail)

    def test_overlap_is_caught(self):
        # 把 cache 的边界放宽，让它也认领 dep 任务
        assets = AssetSet.load(NODES)
        agentset = compile_agentset(
            assets,
            [
                {"agent_id": "agent.dep", "route_id": "route.repair-missing-dep",
                 "task_class": "dep-repair"},
                {"agent_id": "agent.generic", "route_id": "route.fix-generic",
                 "task_class": "build-repair"},
            ],
            set_id="overlap",
        )
        res = composition(agentset, [TASK_A["state"]])
        self.assertFalse(res.passed)
        self.assertIn("同时认领", res.detail)

    def test_unclaimed_phase_is_caught(self):
        res = composition(_served().agentset, [{"build": "ok"}])
        self.assertFalse(res.passed)
        self.assertIn("无人认领", res.detail)


class TestRunAll(unittest.TestCase):
    def test_report_aggregates(self):
        report = run_all(_served(), TASK_A, noise={"noise": "1"},
                         phase_states=[TASK_A["state"], TASK_B["state"]])
        self.assertIsInstance(report, DeployReport)
        self.assertEqual(len(report.results), 3)
        self.assertTrue(report.passed, report.describe())
        self.assertIn("PASS", report.describe())

    def test_failure_makes_report_fail(self):
        report = run_all(_served(), TASK_A, noise={"cause": "stale_cache"})
        self.assertFalse(report.passed)
        self.assertIn("FAIL", report.describe())

    def test_check_result_describe(self):
        self.assertIn("FAIL", CheckResult("x", False, "why").describe())


if __name__ == "__main__":
    unittest.main()
