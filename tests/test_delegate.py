import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.cost import value_tokens  # noqa: E402
from eel.model import AssetSet  # noqa: E402
from eel.runner import DELEGATE_TOOL, ExploreAgent, Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

BIG_LOG = "构建日志行 " * 400  # 制造一个"大而只用一次"的上下文

TASK_SMALL = {"id": "small", "task_class": "dep-repair",
              "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
TASK_BIG = {"id": "big", "task_class": "dep-repair",
            "state": {"repo": "demo", "build": "broken", "cause": "missing_dep",
                      "big_log": True, "log_blob": BIG_LOG}}


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"dlg-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


def _runner(assets: AssetSet, workdir: Path) -> Runner:
    return Runner(
        assets, demo_toolbox(), agent=ExploreAgent(waste_prob=0.0),
        run_dir=workdir, model_version="fake-1", asset_set_commit="test",
    )


class TestDelegationRouting(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = _runner(self.assets, self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_delegate_flow_declares_the_primitive(self):
        flow = self.assets["flow.delegate-repair"]
        self.assertEqual(flow.action.tool, DELEGATE_TOOL)
        self.assertEqual(flow.action.args["route"], "route.repair-missing-dep")

    def test_heavy_route_wins_when_log_is_present(self):
        res = self.runner.run(TASK_BIG, seed=0)
        self.assertEqual(res.route, "route.heavy-repair")
        self.assertTrue(res.success)

    def test_direct_route_still_wins_without_the_flag(self):
        res = self.runner.run(TASK_SMALL, seed=0)
        self.assertEqual(res.route, "route.repair-missing-dep")


class TestDelegationSemantics(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = _runner(self.assets, self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_child_returns_only_declared_writes(self):
        res = self.runner.run(TASK_BIG, seed=0)
        # 父层只拿回 build/tests；大日志没有被写回父状态
        self.assertEqual(res.state.get("tests"), "pass")
        self.assertEqual(res.state.get("build"), "ok")
        self.assertIn("log_blob", res.state)  # 本来就在父状态里，不是子层写回的

    def test_delegation_does_not_lose_quality(self):
        direct = self.runner.run(TASK_SMALL, seed=0)
        delegated = self.runner.run(TASK_BIG, seed=0)
        self.assertTrue(direct.success)
        self.assertTrue(delegated.success)

    def test_child_assets_count_as_used(self):
        res = self.runner.run(TASK_BIG, seed=0)
        used = set(res.used_assets)
        self.assertIn("flow.delegate-repair", used)
        self.assertIn("flow.install", used)  # 子代理里执行的也记在账上
        self.assertIn("flow.tests", used)


class TestDelegationCost(unittest.TestCase):
    """委派是唯一能让面积从 n² 退回 n 的机制。"""

    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = _runner(self.assets, self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_initial_context_is_counted(self):
        """任务本身也是上下文：大日志要被算进去，否则委派省不出差异。"""
        small = self.runner.run(TASK_SMALL, seed=0)
        big = self.runner.run(TASK_BIG, seed=0)
        self.assertGreater(big.area, small.area)

    def test_delegation_pays_for_the_log_once_not_every_step(self):
        # 直做同一批大日志任务：禁用 heavy 路由 → 每步都带大日志
        direct = self.runner.run(
            TASK_BIG, seed=0, disabled=frozenset({"route.heavy-repair"})
        )
        delegated = self.runner.run(TASK_BIG, seed=0)
        self.assertTrue(direct.success)
        self.assertTrue(delegated.success)
        self.assertLess(delegated.area, direct.area)

    def test_slicing_excludes_undeclared_state(self):
        """切片只含 reads 声明的句柄——这是"上下文纯净"的可测形式。"""
        flow = self.assets["flow.delegate-repair"]
        self.assertNotIn("log_blob", flow.reads)
        self.assertGreater(value_tokens({"log_blob": BIG_LOG}), 1000)


if __name__ == "__main__":
    unittest.main()
