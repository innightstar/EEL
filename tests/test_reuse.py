import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import Asset, AssetSet  # noqa: E402
from eel.reuse import (  # noqa: E402
    ReuseRecord,
    bindable,
    binding_report,
    missing_handles,
    reuse_ledger,
    single_context,
    transferable,
)
from eel.runner import ExploreAgent, Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASK_A = {"id": "task-a", "task_class": "dep-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
TASK_B = {"id": "task-b", "task_class": "cache-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}}


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / uuid.uuid4().hex[:8]
    d.mkdir()
    return d


class TestBinding(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_missing_handles_detected(self):
        asset = self.assets["flow.install"]
        self.assertEqual(missing_handles(asset, {"build": "broken"}), ["cause"])

    def test_bindable_when_handles_present(self):
        asset = self.assets["flow.install"]
        self.assertTrue(bindable(asset, {"cause": "missing_dep", "build": "broken"}))

    def test_route_needs_nothing_its_subtree_produces(self):
        """路线承诺的终态由子树产出，不能算成对环境的需求。"""
        report = binding_report(self.assets, {"build": "broken"})
        self.assertNotIn("route.repair-missing-dep", report)
        self.assertIn("flow.install", report)  # 它真的需要 cause

    def test_binding_report_lists_unbindable(self):
        report = binding_report(self.assets, {"repo": "x"})
        self.assertIn("flow.install", report)
        self.assertIn("cause", report["flow.install"])

    def test_expects_handle_not_written_counts_as_requirement(self):
        asset = Asset.from_dict({
            "id": "x", "kind": "flow", "action": {"tool": "t"},
            "reads": [], "writes": ["b"], "expects": {"c": "ok"},
        })
        self.assertEqual(missing_handles(asset, {}), ["c"])

    def test_expects_handle_written_by_self_is_not_requirement(self):
        """后置条件里自己产出的句柄是承诺，不是对环境的要求。"""
        asset = Asset.from_dict({
            "id": "x", "kind": "flow", "action": {"tool": "t"},
            "reads": [], "writes": ["b"], "expects": {"b": "ok"},
        })
        self.assertEqual(missing_handles(asset, {}), [])


class TestReuseRecord(unittest.TestCase):
    def test_cross_context_requires_class_outside_origin(self):
        rec = ReuseRecord("a", "cls1", {"cls1"}, 3, 3)
        self.assertEqual(rec.verdict, "single-context")
        rec.validated_on.add("cls2")
        self.assertEqual(rec.verdict, "cross-context")
        self.assertEqual(rec.transfer, {"cls2"})

    def test_no_validation_is_unvalidated(self):
        rec = ReuseRecord("a", "cls1", set(), 5, 0)
        self.assertEqual(rec.verdict, "unvalidated")


class TestLedgerFromRuns(unittest.TestCase):
    """复用证据只来自后置条件成立的执行，且必须跨任务类。"""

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

    def test_rebuild_gains_cross_class_evidence_via_route_composition(self):
        results = [self.runner.run(TASK_A, seed=0), self.runner.run(TASK_B, seed=0)]
        ledger = reuse_ledger(self.assets, results)
        rec = ledger["flow.rebuild"]
        self.assertEqual(rec.origin_class, "dep-repair")
        self.assertEqual(rec.validated_on, {"dep-repair", "cache-repair"})
        self.assertIn("flow.rebuild", transferable(self.assets, results))

    def test_class_specific_flow_stays_single_context(self):
        results = [self.runner.run(TASK_A, seed=0), self.runner.run(TASK_B, seed=0)]
        self.assertIn("flow.install", single_context(self.assets, results))
        self.assertNotIn("flow.install", transferable(self.assets, results))

    def test_failed_postcondition_does_not_count_as_validation(self):
        # 在 cache-repair 类上 install 会失败，因此不能给 flow.install 记跨类证据
        results = [self.runner.run(TASK_B, seed=0)]
        ledger = reuse_ledger(self.assets, results)
        self.assertNotIn("cache-repair", ledger["flow.install"].validated_on)

    def test_exploration_is_not_reuse_evidence(self):
        # 全禁用路线 → 纯探索成功，但没有任何资产被验证
        results = [
            self.runner.run(
                TASK_A,
                disabled=frozenset({"route.repair-missing-dep", "route.repair-cache",
                                    "route.fix-generic"}),
                seed=0,
            )
        ]
        self.assertTrue(results[0].success)
        self.assertEqual(results[0].validated, [])
        ledger = reuse_ledger(self.assets, results)
        self.assertEqual(ledger["flow.install"].validations, 0)


if __name__ == "__main__":
    unittest.main()
