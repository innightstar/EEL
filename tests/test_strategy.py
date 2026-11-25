import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.strategy import (  # noqa: E402
    CATEGORIES,
    INNOVATE,
    OPTIMIZE,
    PRESETS,
    REPAIR,
    Strategy,
    classify,
    get,
)


class TestPresets(unittest.TestCase):
    def test_weights_sum_to_one(self):
        for name, preset in PRESETS.items():
            self.assertAlmostEqual(sum(preset.weights().values()), 1.0, msg=name)

    def test_unknown_name_raises_with_hint(self):
        with self.assertRaises(KeyError) as ctx:
            get("nope")
        self.assertIn("balanced", str(ctx.exception))

    def test_preset_semantics(self):
        self.assertGreater(get("innovate").innovate, get("balanced").innovate)
        self.assertGreater(get("harden").repair, get("balanced").repair)
        self.assertEqual(get("repair-only").innovate, 0.0)


class TestAllocate(unittest.TestCase):
    def test_allocate_is_exact(self):
        for name, preset in PRESETS.items():
            for budget in (1, 2, 3, 7, 10, 33):
                alloc = preset.allocate(budget)
                self.assertEqual(sum(alloc.values()), budget, f"{name}/{budget}: {alloc}")

    def test_zero_budget(self):
        self.assertEqual(set(get("balanced").allocate(0).values()), {0})

    def test_innovation_is_never_rounded_away(self):
        """配额被四舍五入抹成 0，等于悄悄取消创新。"""
        preset = Strategy("tiny", 0.05, 0.95, 0.0)
        for budget in range(3, 12):
            alloc = preset.allocate(budget)
            self.assertGreaterEqual(alloc[INNOVATE], 1, f"budget={budget} → {alloc}")

    def test_small_budget_still_covers_each_category(self):
        alloc = get("harden").allocate(3)
        self.assertEqual(sum(alloc.values()), 3)
        for c in CATEGORIES:
            self.assertGreaterEqual(alloc[c], 1)

    def test_budget_below_category_count_can_starve(self):
        alloc = get("balanced").allocate(2)
        self.assertEqual(sum(alloc.values()), 2)

    def test_negative_budget(self):
        self.assertEqual(get("balanced").allocate(-5)[INNOVATE], 0)


class TestClassify(unittest.TestCase):
    def test_topology_change_is_innovation(self):
        self.assertEqual(classify({"kind": "add_route"}), INNOVATE)
        self.assertEqual(classify({"kind": "new_asset"}), INNOVATE)

    def test_parameter_change_is_optimization(self):
        self.assertEqual(classify({"kind": "change_expects"}), OPTIMIZE)
        self.assertEqual(classify({"kind": "reorder"}), OPTIMIZE)

    def test_counterexample_fix_wins_over_shape(self):
        """修反例优先于形状：它在补边界，不属于"锦上添花"。"""
        self.assertEqual(
            classify({"kind": "add_route", "fixes_counterexample": True}), REPAIR
        )

    def test_unknown_shape_is_conservative(self):
        self.assertEqual(classify({}), OPTIMIZE)
        self.assertEqual(classify({"kind": "???"}), OPTIMIZE)

    def test_explicit_repair_kind(self):
        self.assertEqual(classify({"kind": "repair"}), REPAIR)


if __name__ == "__main__":
    unittest.main()
