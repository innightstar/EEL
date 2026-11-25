import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.admission import (  # noqa: E402
    ACCEPT,
    CONTINUE,
    REJECT,
    PairOutcome,
    admit,
    gate,
    replace_asset,
    spr_llr,
    win_loss_tie,
)
from eel.lifecycle import (  # noqa: E402
    AssetState,
    Lifecycle,
    Status,
    apply_verdict,
    apply_warmup,
    due_for_warmup,
)
from eel.ledger import Cell, ReuseLedger  # noqa: E402
from eel.model import Asset, AssetSet  # noqa: E402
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
    d = base / f"m2-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


def _runner(assets: AssetSet, workdir: Path) -> Runner:
    return Runner(
        assets,
        demo_toolbox(),
        agent=ExploreAgent(waste_prob=0.0),
        run_dir=workdir / "runs",
        model_version="fake-1",
        asset_set_commit="test",
    )


class TestReuseLedger(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = _runner(self.assets, self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_records_are_keyed_by_version_and_model(self):
        ledger = ReuseLedger().extend(
            [self.runner.run(TASK_A, seed=0), self.runner.run(TASK_B, seed=0)],
            self.assets,
        )
        cell = Cell("flow.rebuild", self.assets["flow.rebuild"].version, "cache-repair", "fake-1")
        self.assertIn(cell, ledger.validated)
        self.assertEqual(ledger.models(), ["fake-1"])

    def test_transfer_excludes_origin_class(self):
        ledger = ReuseLedger().extend(
            [self.runner.run(TASK_A, seed=0), self.runner.run(TASK_B, seed=0)],
            self.assets,
        )
        self.assertEqual(ledger.transfer("flow.rebuild", self.assets), ["cache-repair"])
        self.assertEqual(ledger.transfer("flow.install", self.assets), [])

    def test_merge_accumulates_across_sessions(self):
        first = ReuseLedger().extend([self.runner.run(TASK_A, seed=0)], self.assets)
        second = ReuseLedger().extend([self.runner.run(TASK_A, seed=1)], self.assets)
        merged = first.merge(second)
        self.assertEqual(merged.validated_on_any_version("flow.install"), 2)

    def test_version_bump_makes_old_evidence_stale(self):
        ledger = ReuseLedger().extend([self.runner.run(TASK_A, seed=0)], self.assets)
        self.assets["flow.install"].version += 1
        self.assertEqual(ledger.transfer("flow.install", self.assets), [])
        self.assertTrue(any(c.asset_id == "flow.install" for c in ledger.stale_cells(self.assets)))

    def test_model_dimension_separates_evidence(self):
        ledger = ReuseLedger().extend([self.runner.run(TASK_A, seed=0)], self.assets)
        self.assertEqual(ledger.classes("flow.install", self.assets, "other-model"), [])

    def test_roundtrip(self):
        ledger = ReuseLedger().extend([self.runner.run(TASK_A, seed=0)], self.assets)
        restored = ReuseLedger.from_dict(ledger.to_dict())
        self.assertEqual(restored.validated, ledger.validated)


class TestWinLoss(unittest.TestCase):
    def test_quality_dominates_cost(self):
        pairs = [PairOutcome("t", quality_delta=-1.0, step_delta=5.0)]
        self.assertEqual(win_loss_tie(pairs), (0, 1, 0))

    def test_cost_only_counts_beyond_effect(self):
        self.assertEqual(win_loss_tie([PairOutcome("t", 0.0, 0.3)], step_effect=0.5), (0, 0, 1))
        self.assertEqual(win_loss_tie([PairOutcome("t", 0.0, 0.6)], step_effect=0.5), (1, 0, 0))

    def test_llr_moves_with_evidence(self):
        self.assertGreater(spr_llr(3, 0), 0)
        self.assertLess(spr_llr(0, 3), 0)
        self.assertEqual(spr_llr(0, 0), 0.0)


class TestAdmit(unittest.TestCase):
    def test_accepts_clear_cost_win(self):
        pairs = [PairOutcome("t", 0.0, 1.0)] * 12
        result = admit(pairs, max_pairs=20)
        self.assertEqual(result.action, ACCEPT)

    def test_rejects_clear_loss(self):
        pairs = [PairOutcome("t", 0.0, -1.0)] * 8
        self.assertEqual(admit(pairs, max_pairs=20).action, REJECT)

    def test_budget_exhausted_is_reject(self):
        pairs = [PairOutcome("t", 0.0, 0.0)] * 6
        result = admit(pairs, max_pairs=6)
        self.assertEqual(result.action, REJECT)
        self.assertIn("预算", result.reason)

    def test_insufficient_evidence_continues(self):
        pairs = [PairOutcome("t", 0.0, 1.0)] * 2
        self.assertEqual(admit(pairs, max_pairs=20).action, CONTINUE)

    def test_stops_early(self):
        pairs = [PairOutcome("t", 0.0, 1.0)] * 50
        self.assertLess(admit(pairs, max_pairs=50).pairs, 50)


class TestGate(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = _runner(self.assets, self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_replace_asset_does_not_mutate_original(self):
        cand = Asset.from_dict(self.assets["flow.tests"].to_dict())
        cand.version += 1
        clone = replace_asset(self.assets, cand)
        self.assertEqual(clone["flow.tests"].version, cand.version)
        self.assertNotEqual(self.assets["flow.tests"].version, cand.version)

    def test_slower_candidate_is_rejected(self):
        """给 route 加一步冗余诊断，质量不变但更慢 → 拒绝。"""
        slow = Asset.from_dict(self.assets["route.repair-missing-dep"].to_dict())
        slow.children = ["flow.inspect", "flow.install", "flow.rebuild", "flow.tests"]
        result = gate(self.runner, slow, [TASK_A], max_pairs=20, repeats=6)
        self.assertEqual(result.action, REJECT)

    def test_faster_candidate_is_accepted(self):
        """ incumbent 多一步诊断，候选把它去掉 → 质量不掉且更省 → 接受。"""
        slow = Asset.from_dict(self.assets["route.repair-missing-dep"].to_dict())
        slow.children = ["flow.inspect", "flow.install", "flow.rebuild", "flow.tests"]
        slow_assets = replace_asset(self.assets, slow)
        slow_runner = _runner(slow_assets, self.workdir / "slow")

        fast = Asset.from_dict(self.assets["route.repair-missing-dep"].to_dict())
        result = gate(slow_runner, fast, [TASK_A], max_pairs=30, repeats=12)
        self.assertEqual(result.action, ACCEPT)

    def test_candidate_that_loses_coverage_is_rejected(self):
        """去掉 route 里的测试步：探索会补上，质量不掉但也无收益 → 无定论即拒绝。"""
        route = Asset.from_dict(self.assets["route.repair-missing-dep"].to_dict())
        route.children = ["flow.install", "flow.rebuild"]
        result = gate(self.runner, route, [TASK_A], max_pairs=6, repeats=6)
        self.assertEqual(result.action, REJECT)


class TestLifecycle(unittest.TestCase):
    def test_keep_does_not_promote_cold(self):
        state = AssetState("a")
        apply_verdict(state, "cold")
        apply_verdict(state, "keep")
        self.assertEqual(state.status, Status.COLD.value)

    def test_cold_then_revert_retires(self):
        state = AssetState("a")
        apply_verdict(state, "cold")
        apply_verdict(state, "revert", "harmful")
        self.assertEqual(state.status, Status.RETIRED.value)

    def test_retired_is_terminal(self):
        state = AssetState("a")
        apply_verdict(state, "revert")
        apply_verdict(state, "cold")
        self.assertEqual(state.status, Status.RETIRED.value)

    def test_warmup_success_promotes(self):
        state = AssetState("a")
        apply_verdict(state, "cold")
        apply_warmup(state, True)
        self.assertEqual(state.status, Status.HOT.value)

    def test_warmup_failures_retire(self):
        state = AssetState("a")
        apply_verdict(state, "cold")
        for _ in range(3):
            apply_warmup(state, False, retire_after=3)
        self.assertEqual(state.status, Status.RETIRED.value)

    def test_quota_never_zero_when_cold_exists(self):
        cold = [AssetState("a", status=Status.COLD.value)]
        self.assertEqual(due_for_warmup(cold, quota=0), ["a"])

    def test_no_cold_no_warmup(self):
        self.assertEqual(due_for_warmup([AssetState("a")]), [])

    def test_store_roundtrip(self):
        lc = Lifecycle()
        lc.apply("a", "cold", "useless")
        restored = Lifecycle.from_dict(lc.to_dict())
        self.assertEqual(restored.state("a").status, Status.COLD.value)
        self.assertEqual(restored.summary()["cold"], 1)


if __name__ == "__main__":
    unittest.main()
