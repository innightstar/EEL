import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import Action, Asset, AssetKind, AssetSet, Rationale  # noqa: E402
from eel.share import collect  # noqa: E402
from eel.trace import TraceRecord  # noqa: E402


def _rec(seq, aid, tokens=10, outcome="ok"):
    return TraceRecord(task_id="t", seq=seq, asset_id=aid, outcome=outcome,
                       context_tokens=tokens, postcondition_ok=True)


def _assets(*pairs):
    table = {}
    for aid, tool in pairs:
        table[aid] = Asset(id=aid, kind=AssetKind.FLOW,
                           why=Rationale(claim="c", evidence=["t"]),
                           action=Action(tool), writes=["x"])
    return AssetSet(assets=table, roots=[])


class TestFlowLevel(unittest.TestCase):
    def test_asset_used_by_two_classes_is_shared(self):
        usage = collect([("a", [_rec(0, "f.one")]), ("b", [_rec(0, "f.one")])])
        self.assertEqual(usage.shared_assets(), {"f.one": {"a", "b"}})
        self.assertEqual(usage.flow_reuse_ratio(), 1.0)

    def test_exclusive_assets_are_not_shared(self):
        usage = collect([("a", [_rec(0, "f.a")]), ("b", [_rec(0, "f.b")])])
        self.assertEqual(usage.shared_assets(), {})
        self.assertEqual(usage.flow_reuse_ratio(), 0.0)

    def test_cost_is_split_across_using_classes(self):
        usage = collect([("a", [_rec(0, "f.one", tokens=100)]),
                         ("b", [_rec(0, "f.one", tokens=100)])])
        got = usage.allocated("a")
        self.assertEqual(got["own"], 100.0)
        # 200 的总成本，两个类各摊 100
        self.assertEqual(got["allocated"], 100.0)
        self.assertEqual(got["own"] - got["allocated"], 0.0)

    def test_exclusive_cost_is_paid_in_full(self):
        usage = collect([("a", [_rec(0, "f.a", tokens=80)]),
                         ("b", [_rec(0, "f.b", tokens=20)])])
        self.assertEqual(usage.allocated("a")["allocated"], 80.0)

    def test_skipped_records_are_ignored(self):
        usage = collect([("a", [_rec(0, "f.one", outcome="skipped")])])
        self.assertEqual(usage.asset_classes, {})


class TestToolLevel(unittest.TestCase):
    def test_tools_shared_even_when_flows_are_not(self):
        assets = _assets(("f.a1", "csv_load"), ("f.b1", "csv_load"), ("f.a2", "pivot"))
        usage = collect(
            [("a", [_rec(0, "f.a1"), _rec(1, "f.a2")]),
             ("b", [_rec(0, "f.b1")])],
            assets,
        )
        # 流级：三条流互不相同 → 0%
        self.assertEqual(usage.flow_reuse_ratio(), 0.0)
        # 工具级：csv_load 被两个类用过 → 50%
        self.assertEqual(usage.tool_reuse_ratio(), 0.5)
        self.assertIn("csv_load", usage.shared_tools())

    def test_unknown_asset_has_no_tool(self):
        usage = collect([("a", [_rec(0, "f.ghost")])], _assets())
        self.assertEqual(usage.tool_classes, {})


class TestDescribe(unittest.TestCase):
    def test_reports_both_levels(self):
        assets = _assets(("f.a1", "csv_load"), ("f.b1", "csv_load"))
        usage = collect([("a", [_rec(0, "f.a1", tokens=50)]),
                         ("b", [_rec(0, "f.b1", tokens=50)])], assets)
        text = usage.describe()
        self.assertIn("流级复用率 0%", text)
        self.assertIn("工具级复用率 100%", text)
        self.assertIn("按均摊应承担", text)

    def test_empty_is_reported(self):
        self.assertIn("无法计量", collect([]).describe())


if __name__ == "__main__":
    unittest.main()
