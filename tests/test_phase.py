import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import (  # noqa: E402
    Action,
    Asset,
    AssetKind,
    AssetSet,
    Precondition,
    Rationale,
)
from eel.phase import (  # noqa: E402
    BOTTLENECK,
    CAPABILITY,
    CONVERGE,
    DIRECTED,
    EXPLORE,
    HUMAN,
    MODEL,
    MUTATION,
    NO_REDUNDANCY,
    SEARCH,
    MutationAttempt,
    assess,
)
from eel.trace import TraceRecord  # noqa: E402


def _flow(aid, *, reads=(), writes=()):
    return Asset(
        id=aid, kind=AssetKind.FLOW, why=Rationale(claim="c", evidence=["t"]),
        action=Action("noop"), reads=list(reads), writes=list(writes),
    )


def _route(children, expects=None):
    return Asset(
        id="route.r", kind=AssetKind.ROUTE, why=Rationale(claim="c", evidence=["t"]),
        entry=Precondition(all_of=["phase == go"]), children=list(children),
        expects=expects or {},
    )


def _assets(*assets):
    return AssetSet(
        assets={a.id: a for a in assets},
        roots=[a.id for a in assets if a.kind is AssetKind.ROUTE],
    )


def _rec(seq, aid, tokens=10, outcome="ok"):
    return TraceRecord(task_id="t", seq=seq, asset_id=aid, outcome=outcome,
                       context_tokens=tokens, postcondition_ok=True)


def _clean_assets():
    """一个结构上无可指摘的资产集：无零效应、无跳过、面积平。"""
    a = _flow("f.a", writes=["x"])
    b = _flow("f.b", reads=["x"], writes=["y"])
    return _assets(a, b, _route(["f.a", "f.b"], {"y": "ok"}))


def _traces(n=3, ids=("f.a", "f.b")):
    return [[_rec(i, aid) for i, aid in enumerate(ids)] for _ in range(n)]


def _bad_attempts(k, *, q_fail=True):
    return [MutationAttempt(candidate=f"c{i}", gain_area=0.0, gain_success=0.0,
                            postcondition_failed=q_fail, trials=3) for i in range(k)]


class TestSampleGating(unittest.TestCase):
    def test_thin_samples_force_explore(self):
        verdict = assess(_clean_assets(), _traces(1), [], min_observations=3)
        self.assertEqual(verdict.phase, EXPLORE)
        self.assertEqual(verdict.actor, MUTATION)
        self.assertIn("样本不足", verdict.reason)

    def test_no_traces_is_explore(self):
        verdict = assess(_clean_assets(), [], [], min_observations=3)
        self.assertEqual(verdict.phase, EXPLORE)


class TestConverge(unittest.TestCase):
    def test_structural_proposals_win_when_samples_ready(self):
        a = _flow("f.useless", writes=["orphan"])
        b = _flow("f.useful", writes=["out"])
        assets = _assets(a, b, _route(["f.useless", "f.useful"], {"out": "ok"}))
        verdict = assess(assets, _traces(ids=("f.useless", "f.useful")), [])
        self.assertEqual(verdict.phase, CONVERGE)
        self.assertEqual(verdict.actor, DIRECTED)
        self.assertIn("f.useless", verdict.evidence["proposals"])

    def test_proposals_do_not_fire_without_samples(self):
        a = _flow("f.useless", writes=["orphan"])
        b = _flow("f.useful", writes=["out"])
        assets = _assets(a, b, _route(["f.useless", "f.useful"], {"out": "ok"}))
        verdict = assess(assets, _traces(1, ids=("f.useless", "f.useful")), [])
        self.assertEqual(verdict.phase, EXPLORE)
        self.assertIn("样本不足", verdict.reason)


class TestMutationWindow(unittest.TestCase):
    def test_not_enough_attempts_yet(self):
        verdict = assess(_clean_assets(), _traces(), _bad_attempts(2), stall_rounds=5)
        self.assertEqual(verdict.phase, EXPLORE)
        self.assertIn("2/5", verdict.reason)

    def test_a_winner_resets_the_stall(self):
        attempts = _bad_attempts(4) + [MutationAttempt("win", gain_area=40.0, trials=3)]
        verdict = assess(_clean_assets(), _traces(), attempts, stall_rounds=5)
        self.assertEqual(verdict.phase, EXPLORE)
        self.assertIn("还没到瓶颈", verdict.reason)

    def test_gain_in_success_also_counts(self):
        attempts = _bad_attempts(4) + [MutationAttempt("win", gain_success=0.1, trials=3)]
        verdict = assess(_clean_assets(), _traces(), attempts, stall_rounds=5)
        self.assertEqual(verdict.phase, EXPLORE)


class TestBottleneckKinds(unittest.TestCase):
    def test_q_failures_mean_capability_bottleneck(self):
        verdict = assess(_clean_assets(), _traces(), _bad_attempts(5, q_fail=True),
                         stall_rounds=5)
        self.assertEqual(verdict.phase, BOTTLENECK)
        self.assertEqual(verdict.bottleneck_kind, CAPABILITY)
        self.assertEqual(verdict.actor, MODEL)
        self.assertIn("加搜索预算无用", verdict.reason)

    def test_destructive_only_failures_mean_no_redundancy(self):
        """盲删必然破坏 Q——那是"没有冗余"，不是"模型做不到"。"""
        destructive = [
            MutationAttempt(f"d{i}", postcondition_failed=True, trials=3,
                            intent_preserves_q=False)
            for i in range(5)
        ]
        verdict = assess(_clean_assets(), _traces(), destructive, stall_rounds=5)
        self.assertEqual(verdict.bottleneck_kind, NO_REDUNDANCY)
        self.assertEqual(verdict.actor, HUMAN)
        self.assertIn("不是换模型", verdict.reason)

    def test_passing_but_no_gain_means_search_bottleneck(self):
        verdict = assess(_clean_assets(), _traces(), _bad_attempts(5, q_fail=False),
                         stall_rounds=5)
        self.assertEqual(verdict.phase, BOTTLENECK)
        self.assertEqual(verdict.bottleneck_kind, SEARCH)
        self.assertEqual(verdict.actor, HUMAN)
        self.assertIn("局部最优", verdict.reason)

    def test_preserving_failures_outrank_destructive_ones(self):
        mixed = [MutationAttempt(f"p{i}", postcondition_failed=True, trials=3,
                                 intent_preserves_q=True) for i in range(3)]
        mixed += [MutationAttempt(f"d{i}", postcondition_failed=True, trials=3,
                                  intent_preserves_q=False) for i in range(2)]
        verdict = assess(_clean_assets(), _traces(), mixed, stall_rounds=5)
        self.assertEqual(verdict.bottleneck_kind, CAPABILITY)
        self.assertEqual(verdict.evidence["q_preserving_failures"], 3)

    def test_only_recent_rounds_matter(self):
        old_good = [MutationAttempt(f"old{i}", gain_area=99.0, trials=3) for i in range(5)]
        recent_bad = _bad_attempts(5)
        verdict = assess(_clean_assets(), _traces(), old_good + recent_bad, stall_rounds=5)
        self.assertEqual(verdict.phase, BOTTLENECK)

    def test_describe_carries_the_kind(self):
        verdict = assess(_clean_assets(), _traces(), _bad_attempts(5), stall_rounds=5)
        self.assertIn("capability", verdict.describe())
        self.assertIn("model", verdict.describe())


if __name__ == "__main__":
    unittest.main()
