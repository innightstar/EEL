import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.closure import ablation_unit, call_closure, effect_closure  # noqa: E402
from eel.graph import (  # noqa: E402
    AFFECTS,
    INVOKES,
    build_graph,
    integrity_report,
    orphan_assets,
    unrouted_assets,
)
from eel.model import Asset, AssetSet  # noqa: E402

NODES = ROOT / "assets" / "nodes"


class TestGraph(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)
        self.graph = build_graph(self.assets)

    def test_invokes_edges_follow_children(self):
        children = set(self.graph.out("route.repair-missing-dep", INVOKES))
        self.assertEqual(children, {"flow.install", "flow.rebuild", "flow.tests"})

    def test_affects_edges_follow_handles_not_children(self):
        # flow.install 写 build，flow.rebuild / flow.tests 读 build
        consumers = set(self.graph.out("flow.install", AFFECTS))
        self.assertIn("flow.rebuild", consumers)
        self.assertIn("flow.tests", consumers)

    def test_two_edge_kinds_are_separate(self):
        self.assertEqual(self.graph.out("flow.install", INVOKES), [])
        self.assertNotEqual(self.graph.out("flow.install", AFFECTS), [])


class TestClosures(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)
        self.graph = build_graph(self.assets)

    def test_call_closure_is_empty_for_leaf_flow(self):
        self.assertEqual(call_closure(self.graph, "flow.install"), set())

    def test_effect_closure_sees_hidden_consumers(self):
        """R1 的核心断言：效应消费者不在调用闭包里。"""
        effect = effect_closure(self.graph, "flow.install")
        call = call_closure(self.graph, "flow.install")
        self.assertIn("flow.tests", effect)
        self.assertNotIn("flow.tests", call)
        self.assertTrue(effect - call)

    def test_ablation_unit_unions_both(self):
        unit = ablation_unit(self.graph, "flow.install")
        self.assertEqual(unit["asset"], {"flow.install"})
        self.assertEqual(unit["call"], set())
        self.assertIn("flow.tests", unit["union"])

    def test_rebuild_affects_tests(self):
        # rebuild 写 build，tests 读 build → 效应边存在，但结构上仍是兄弟
        self.assertIn("flow.tests", effect_closure(self.graph, "flow.rebuild"))
        self.assertEqual(call_closure(self.graph, "flow.rebuild"), set())


class TestIntegrity(unittest.TestCase):
    def test_shipped_bundle_is_clean(self):
        assets = AssetSet.load(NODES)
        self.assertEqual(integrity_report(assets), [])

    def test_dangling_child_detected(self):
        assets = AssetSet.load(NODES)
        broken = assets["route.fix-generic"]
        broken.children = list(broken.children) + ["does.not.exist"]
        problems = integrity_report(assets)
        self.assertTrue(any("does.not.exist" in p for p in problems))

    def test_missing_effect_handles_detected(self):
        assets = AssetSet.load(NODES)
        assets["flow.tests"].reads = []
        assets["flow.tests"].writes = []
        problems = integrity_report(assets)
        self.assertTrue(any("effect_handles" in p for p in problems))

    def test_orphans(self):
        assets = AssetSet.load(NODES)
        self.assertEqual(orphan_assets(assets), [])
        # 未挂上任何路线 ≠ 结构孤儿：它只是死资产候选
        self.assertIn("flow.inspect", unrouted_assets(assets))

        # 造一个真正的结构孤儿：有子节点但无人引用、也不是根
        assets["flow.tests"].children = ["flow.rebuild"]
        assets.assets["ghost"] = Asset.from_dict(
            {"id": "ghost", "kind": "route", "children": ["flow.rebuild"]}
        )
        assets.roots = [r for r in assets.roots if r != "ghost"]
        self.assertIn("ghost", orphan_assets(assets))


if __name__ == "__main__":
    unittest.main()
