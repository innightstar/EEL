import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.runner import RunResult  # noqa: E402
from eel.specialize import (  # noqa: E402
    MAX_DEVIATION,
    MAX_EXPLORATION,
    MIN_INSTANCES,
    compile_ready,
    plan,
    readiness,
    report_text,
)

NODES = ROOT / "assets" / "nodes"
ROUTE = "route.repair-missing-dep"


def _run(task_id: str, *, route=ROUTE, steps=3, explore=0, deviation=False,
         area=100, validated=None, success=True) -> RunResult:
    return RunResult(
        task_id=task_id,
        success=success,
        steps=steps,
        confidence=1.0,
        deviation=deviation,
        area=area,
        explore_steps=explore,
        validated=[ROUTE, "flow.install"] if validated is None else validated,
        route=route,
        task_class="dep-repair",
    )


class TestReadiness(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_clean_route_is_ready(self):
        runs = [_run(f"t{i}") for i in range(3)]
        rep = readiness(self.assets, ROUTE, runs)
        self.assertTrue(rep.ready, rep.blockers)
        self.assertEqual(rep.validated_instances, 3)
        self.assertEqual(rep.exploration_ratio, 0.0)

    def test_exploration_ratio_blocks(self):
        """路线之外还在兜底 → 不能特化，否则把兜底一起冻掉。"""
        runs = [_run(f"t{i}", steps=3, explore=1) for i in range(3)]  # 33% 探索
        rep = readiness(self.assets, ROUTE, runs)
        self.assertFalse(rep.ready)
        self.assertTrue(any("探索占比" in b for b in rep.blockers))
        self.assertGreater(rep.exploration_ratio, MAX_EXPLORATION)

    def test_deviation_blocks(self):
        runs = [_run(f"t{i}", deviation=True) for i in range(3)]
        rep = readiness(self.assets, ROUTE, runs)
        self.assertFalse(rep.ready)
        self.assertTrue(any("偏离率" in b for b in rep.blockers))
        self.assertGreater(rep.deviation_rate, MAX_DEVIATION)

    def test_too_few_instances_blocks(self):
        runs = [_run("t0")]
        rep = readiness(self.assets, ROUTE, runs)
        self.assertFalse(rep.ready)
        self.assertTrue(any("实例" in b for b in rep.blockers))
        self.assertLess(rep.validated_instances, MIN_INSTANCES)

    def test_repeated_runs_on_same_task_count_once(self):
        """跑十次同一个任务不等于十个实例。"""
        runs = [_run("t0") for _ in range(10)]
        rep = readiness(self.assets, ROUTE, runs)
        self.assertEqual(rep.validated_instances, 1)
        self.assertFalse(rep.ready)

    def test_never_hit_is_blocked(self):
        rep = readiness(self.assets, ROUTE, [_run("t0", route="route.repair-cache")])
        self.assertFalse(rep.ready)
        self.assertTrue(any("从未命中" in b for b in rep.blockers))

    def test_unvalidated_runs_do_not_count_as_instances(self):
        runs = [_run(f"t{i}", validated=[]) for i in range(5)]
        rep = readiness(self.assets, ROUTE, runs)
        self.assertEqual(rep.validated_instances, 0)
        self.assertFalse(rep.ready)


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_ready_sorts_first(self):
        runs = [
            _run("a0"), _run("a1"), _run("a2"),                     # dep 路由：就绪
            _run("b0", route="route.repair-cache", explore=2),      # cache 路由：探索多
        ]
        reports = plan(self.assets, runs, ["route.repair-cache", ROUTE])
        self.assertEqual(reports[0].route_id, ROUTE)
        self.assertTrue(reports[0].ready)
        self.assertFalse(reports[1].ready)

    def test_report_text_mentions_blockers(self):
        reports = plan(self.assets, [_run("t0")], [ROUTE])
        text = report_text(reports)
        self.assertIn("blocked", text)


class TestCompileReady(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_only_ready_routes_are_compiled(self):
        runs = [_run(f"t{i}") for i in range(3)]
        reports = plan(self.assets, runs, [ROUTE])
        agentset = compile_ready(self.assets, reports, "set.ready", factory_commit="abc")
        self.assertEqual(len(agentset.agents), 1)
        self.assertEqual(agentset.agents[0].route, ROUTE)
        self.assertEqual(agentset.agents[0].regression, ["t0", "t1", "t2"])

    def test_blocked_routes_produce_empty_set(self):
        runs = [_run("t0")]
        reports = plan(self.assets, runs, [ROUTE])
        agentset = compile_ready(self.assets, reports, "set.empty")
        self.assertEqual(agentset.agents, [])

    def test_compiled_agent_is_locked(self):
        runs = [_run(f"t{i}") for i in range(3)]
        reports = plan(self.assets, runs, [ROUTE])
        agentset = compile_ready(self.assets, reports, "set.lock")
        before = agentset.agents[0].assets["flow.tests"]["expects"]
        self.assets["flow.tests"].expects = {"tests": "changed"}
        self.assertEqual(agentset.agents[0].assets["flow.tests"]["expects"], before)


if __name__ == "__main__":
    unittest.main()
