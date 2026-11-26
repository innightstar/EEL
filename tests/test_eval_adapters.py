import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.admission import replace_asset  # noqa: E402
from eel.eval_adapters import ServeSubject  # noqa: E402
from eel.evalkit import (  # noqa: E402
    CallableSubject,
    Check,
    EvalTask,
    audit,
    run_suite,
    standard_canaries,
)
from eel.manifest import compile_agentset  # noqa: E402
from eel.model import Asset, AssetSet  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"
ROUTE = "route.repair-missing-dep"

STATE = {"repo": "demo", "build": "broken", "cause": "missing_dep"}

TASKS = [
    EvalTask(id="t1", inputs=STATE,
             checks=[Check("build_ok", "build", "ok"), Check("tests_pass", "tests", "pass")]),
    EvalTask(id="t2", inputs=dict(STATE),
             checks=[Check("build_ok", "build", "ok")]),
]


def _agentset(assets: AssetSet):
    return compile_agentset(
        assets, [{"agent_id": "agent.dep", "route_id": ROUTE, "task_class": "dep-repair"}],
        set_id="s", factory_commit="abc",
    )


class TestOurAgentViaEvalkit(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_healthy_agent_passes(self):
        subject = ServeSubject("our.dep-agent", _agentset(self.assets), demo_toolbox())
        report = run_suite(subject, TASKS, repeats=2)
        self.assertEqual(report.pass_rate(), 1.0)
        self.assertEqual(report.dim_means()["outcome"], 1.0)
        self.assertEqual(report.breadth(), 1.0)

    def test_degraded_agent_scores_lower(self):
        """去掉 tests 这一步：route 级 Q 不成立 → 评价器给 0。"""
        degraded = Asset.from_dict(self.assets[ROUTE].to_dict())
        degraded.children = ["flow.install", "flow.rebuild"]
        patched = replace_asset(self.assets, degraded)

        healthy = run_suite(
            ServeSubject("agent.healthy", _agentset(self.assets), demo_toolbox()), TASKS)
        broken = run_suite(
            ServeSubject("agent.degraded", _agentset(patched), demo_toolbox()), TASKS)

        self.assertGreater(healthy.dim_means()["outcome"], broken.dim_means()["outcome"])
        self.assertLess(broken.pass_rate(), 1.0)

    def test_verdict_comes_only_from_checks(self):
        """判定只来自评价者的断言，与主体自称成功与否无关。"""
        degraded = Asset.from_dict(self.assets[ROUTE].to_dict())
        degraded.children = ["flow.install", "flow.rebuild"]
        patched = replace_asset(self.assets, degraded)
        report = run_suite(
            ServeSubject("agent.degraded", _agentset(patched), demo_toolbox()), TASKS)

        by_task = {r.task_id: r for r in report.results}
        # t1 要 tests=pass，degraded 做不到 → 失败；t2 只要 build=ok → 仍通过
        self.assertFalse(by_task["t1"].passed)
        self.assertFalse(by_task["t1"].checks["tests_pass"])
        self.assertTrue(by_task["t2"].passed)
        self.assertEqual(report.pass_rate(), 0.5)


class TestForeignSubject(unittest.TestCase):
    """关键性质：**不是我们的 agent 也能被同一套仪器评价。**"""

    def _foreign(self, name: str):
        def run(inputs: dict, seed: int):
            # 一个"别人家的 skill"：只知道 inputs，不知道我们的任何结构
            if name == "good":
                return {"build": "ok", "tests": "pass"}
            if name == "partial":
                return {"build": "ok"}
            return {}

        return CallableSubject(name, run)

    def test_foreign_skill_is_scored(self):
        good = run_suite(self._foreign("good"), TASKS)
        partial = run_suite(self._foreign("partial"), TASKS)
        empty = run_suite(self._foreign("empty"), TASKS)
        self.assertEqual(good.dim_means()["outcome"], 1.0)
        self.assertGreater(good.dim_means()["outcome"], partial.dim_means()["outcome"])
        self.assertGreater(partial.dim_means()["outcome"], empty.dim_means()["outcome"])

    def test_canary_audit_works_on_foreign_tasks(self):
        """审计不依赖我们的任务集，只依赖断言。"""
        result = audit(standard_canaries({"build": "ok", "tests": "pass"}, {}), TASKS, repeats=2)
        self.assertTrue(result.passed, result.describe())

    def test_same_instrument_compares_ours_and_theirs(self):
        ours = run_suite(
            ServeSubject("agent.ours", _agentset(AssetSet.load(NODES)), demo_toolbox()), TASKS)
        theirs = run_suite(self._foreign("partial"), TASKS)
        self.assertEqual(ours.dim_means()["outcome"], 1.0)
        self.assertLess(theirs.dim_means()["outcome"], 1.0)
        self.assertEqual(ours.task_ids, theirs.task_ids)  # 同一套任务、同一把尺


if __name__ == "__main__":
    unittest.main()
