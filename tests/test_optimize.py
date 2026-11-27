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
from eel.optimize import (  # noqa: E402
    CONDITION_FLOW,
    DROP_FLOW,
    NARROW_ENTRY,
    analyze,
    report,
)
from eel.trace import TraceRecord  # noqa: E402


def _flow(aid, *, reads=(), writes=(), entry=None):
    return Asset(
        id=aid, kind=AssetKind.FLOW,
        why=Rationale(claim=f"{aid} 有用", evidence=["test"]),
        action=Action("noop"), reads=list(reads), writes=list(writes),
        entry=entry or Precondition(),
    )


def _route(children, expects=None, entry=None):
    return Asset(
        id="route.r", kind=AssetKind.ROUTE,
        why=Rationale(claim="路线", evidence=["test"]),
        entry=entry or Precondition(all_of=["phase == go"]),
        children=list(children), expects=expects or {},
    )


def _assets(*assets):
    table = {a.id: a for a in assets}
    return AssetSet(assets=table, roots=[a.id for a in assets if a.kind is AssetKind.ROUTE])


def _rec(seq, aid, *, tokens=10, outcome="ok", entry_basis=None):
    return TraceRecord(
        task_id="t", seq=seq, asset_id=aid, outcome=outcome,
        context_tokens=tokens, postcondition_ok=True,
        entry_basis=entry_basis or {},
    )


class TestNeverEntered(unittest.TestCase):
    def test_flow_skipped_every_time_is_flagged(self):
        a = _flow("f.never", writes=["x"], entry=Precondition(all_of=["cause == rare"]))
        b = _flow("f.always", writes=["y"])
        assets = _assets(a, b, _route(["f.never", "f.always"], {"y": "ok"}))
        traces = [[_rec(0, "f.never", outcome="skipped"), _rec(1, "f.always")] for _ in range(3)]
        props = analyze(assets, traces)
        self.assertTrue(props)
        self.assertEqual(props[0].action, NARROW_ENTRY)
        self.assertEqual(props[0].asset_id, "f.never")
        self.assertIn("从未成立", props[0].reason)


class TestZeroEffect(unittest.TestCase):
    def test_flow_writes_nobody_reads_is_flagged(self):
        a = _flow("f.useless", writes=["orphan"])
        b = _flow("f.useful", writes=["out"])
        assets = _assets(a, b, _route(["f.useless", "f.useful"], {"out": "ok"}))
        traces = [[_rec(0, "f.useless"), _rec(1, "f.useful")] for _ in range(3)]
        props = analyze(assets, traces)
        self.assertEqual([p.asset_id for p in props], ["f.useless"])
        self.assertEqual(props[0].action, DROP_FLOW)
        self.assertIn("从未被读过", props[0].reason)
        self.assertAlmostEqual(props[0].expected_gain["area_per_task"], 10.0)

    def test_route_expects_counts_as_consumer(self):
        """★ 关键：满足路线 Q 的那一步不能被当成"没人读"。"""
        a = _flow("f.check", writes=["tests"])
        assets = _assets(a, _route(["f.check"], {"tests": "pass"}))
        traces = [[_rec(0, "f.check")] for _ in range(3)]
        self.assertEqual(analyze(assets, traces), [])

    def test_downstream_flow_reads_count_as_consumer(self):
        a = _flow("f.write", writes=["data"])
        b = _flow("f.read", reads=["data"], writes=["done"])
        assets = _assets(a, b, _route(["f.write", "f.read"], {"done": "ok"}))
        traces = [[_rec(0, "f.write"), _rec(1, "f.read")] for _ in range(3)]
        self.assertEqual(analyze(assets, traces), [])


class TestAreaHog(unittest.TestCase):
    def test_dominant_area_flow_is_flagged(self):
        a = _flow("f.big", writes=["x"])
        b = _flow("f.small", reads=["x"], writes=["y"])
        assets = _assets(a, b, _route(["f.big", "f.small"], {"y": "ok"}))
        traces = [[_rec(0, "f.big", tokens=900), _rec(1, "f.small", tokens=100)]
                  for _ in range(3)]
        props = analyze(assets, traces)
        self.assertEqual([p.asset_id for p in props], ["f.big"])
        self.assertEqual(props[0].action, CONDITION_FLOW)
        self.assertGreater(props[0].evidence["share"], 0.35)


class TestGuards(unittest.TestCase):
    def test_no_traces_no_proposals(self):
        assets = _assets(_flow("f", writes=["x"]), _route(["f"], {"x": "ok"}))
        self.assertEqual(analyze(assets, []), [])

    def test_too_few_observations_is_not_enough(self):
        a = _flow("f.useless", writes=["orphan"])
        assets = _assets(a, _route(["f.useless"], {}))
        props = analyze(assets, [[_rec(0, "f.useless")]], min_observations=3)
        self.assertEqual(props, [])

    def test_report_text(self):
        # 空提案列表本身是个结论：浪费不在这四条规则覆盖范围内，此时才轮到变异
        text = report([])
        self.assertIn("没有可定点改进", text)
        self.assertIn("变异", text)

    def test_sorted_by_expected_gain(self):
        big = _flow("f.big", writes=["orphan_big"])
        small = _flow("f.small", writes=["orphan_small"])
        assets = _assets(big, small, _route(["f.big", "f.small"], {}))
        traces = [[_rec(0, "f.big", tokens=500), _rec(1, "f.small", tokens=10)]
                  for _ in range(3)]
        props = analyze(assets, traces)
        gains = [p.expected_gain.get("area_per_task", 0) for p in props]
        self.assertEqual(gains, sorted(gains, reverse=True))


if __name__ == "__main__":
    unittest.main()
