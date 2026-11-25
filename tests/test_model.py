import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import Asset, AssetKind, AssetSet, Precondition  # noqa: E402

NODES = ROOT / "assets" / "nodes"


class TestPrecondition(unittest.TestCase):
    def test_all_of(self):
        p = Precondition(all_of=["build == broken", "cause == missing_dep"])
        self.assertTrue(p.matches({"build": "broken", "cause": "missing_dep"}))
        self.assertFalse(p.matches({"build": "broken", "cause": "stale_cache"}))

    def test_empty_matches_everything(self):
        self.assertTrue(Precondition().matches({}))
        self.assertTrue(Precondition().is_empty())

    def test_any_of(self):
        p = Precondition(any_of=["a == 1", "b == 2"])
        self.assertTrue(p.matches({"a": 1}))
        self.assertTrue(p.matches({"b": 2}))
        self.assertFalse(p.matches({"a": 9}))

    def test_explain_is_recorded_shape(self):
        p = Precondition(all_of=["build == broken"])
        self.assertEqual(p.explain({"build": "broken"}), {"build == broken": True})


class TestAssetSet(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_bundle_loads(self):
        self.assertGreaterEqual(len(self.assets), 8)
        self.assertIn("flow.install", self.assets)
        self.assertEqual(self.assets["flow.install"].kind, AssetKind.FLOW)

    def test_route_traversal_order(self):
        order = [a.id for a in self.assets.traverse("route.repair-missing-dep")]
        self.assertEqual(order, ["route.repair-missing-dep", "flow.install", "flow.rebuild", "flow.tests"])

    def test_disabled_asset_is_skipped(self):
        order = [
            a.id
            for a in self.assets.traverse(
                "route.repair-missing-dep", disabled=frozenset({"flow.install"})
            )
        ]
        self.assertNotIn("flow.install", order)
        self.assertIn("flow.tests", order)

    def test_candidate_routes_respects_precondition(self):
        matched = self.assets.candidate_routes({"build": "broken", "cause": "missing_dep"})
        self.assertIn("route.repair-missing-dep", matched)
        matched_b = self.assets.candidate_routes({"build": "broken", "cause": "stale_cache"})
        self.assertNotIn("route.repair-missing-dep", matched_b)
        self.assertIn("route.fix-generic", matched_b)

    def test_knowledge_not_internal(self):
        internal_ids = {a.id for a in self.assets.internal()}
        self.assertNotIn("knowledge.build-uses-cmake", internal_ids)
        self.assertEqual(len(self.assets.knowledge()), 1)


class TestAssetSerialization(unittest.TestCase):
    def test_roundtrip(self):
        raw = {
            "id": "x",
            "kind": "flow",
            "entry": {"all_of": ["a == 1"]},
            "why": {"claim": "因为 a 是 1", "evidence": ["episode:e1"],
                    "reasoning": "a 为 1 时才可能触发 b", "hypothesis": "cause"},
            "action": {"tool": "inspect", "args": {}},
            "expects": {"b": "ok"},
            "reads": ["a"],
            "writes": ["b"],
            "children": [],
            "safe_to_explore": False,
            "durability": "model_patch",
            "origin": {},
            "invalid_when": ["c == 9"],
            "version": 3,
            "notes": "n",
        }
        asset = Asset.from_dict(raw)
        self.assertEqual(asset.to_dict(), raw)

    def test_backward_compatible_without_why_and_expects(self):
        raw = {"id": "old", "kind": "flow", "action": None}
        asset = Asset.from_dict(raw)
        self.assertTrue(asset.why.is_empty())
        self.assertEqual(asset.expects, {})

    def test_rationale_defaults_to_empty(self):
        raw = {"id": "no-why", "kind": "flow", "action": {"tool": "t"}, "writes": ["b"]}
        self.assertTrue(Asset.from_dict(raw).why.is_empty())


if __name__ == "__main__":
    unittest.main()
