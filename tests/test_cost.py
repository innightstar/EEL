import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.ablation import NoiseFloor, PairedAblation, Summary, verdict  # noqa: E402
from eel.cost import (  # noqa: E402
    BASE_PER_STEP,
    CHARGE_PER_HANDLE,
    PREVIEW_CAP,
    context_of,
    context_tokens,
    instruction_tokens,
    text_tokens,
    value_tokens,
)
from eel.model import Asset, AssetSet  # noqa: E402

NODES = ROOT / "assets" / "nodes"


def _floor(area_tol: float) -> NoiseFloor:
    summary = Summary(4, 1.0, 5.0, 0.0, 1.0, mean_area=200.0)
    return NoiseFloor(summary, steps_tolerance=1e-9, success_tolerance=0.0,
                      area_tolerance=area_tol)


def _pa(d_area: float, d_steps: float, d_succ: float = 0.0) -> PairedAblation:
    base = Summary(4, 1.0, 5.0, 0.0, 1.0, mean_area=200.0)
    abl = Summary(4, 1.0, 5.0, 0.0, 1.0, mean_area=200.0 - d_area)
    return PairedAblation("a", base, abl, d_steps, d_succ, 4, mean_delta_area=d_area)


class TestTokenEstimate(unittest.TestCase):
    def test_cjk_counts_one_per_char(self):
        self.assertEqual(text_tokens("构建"), 2)

    def test_ascii_packs_four_per_token(self):
        self.assertEqual(text_tokens("abcd"), 1)
        self.assertEqual(text_tokens("abcde"), 2)

    def test_empty_is_zero(self):
        self.assertEqual(text_tokens(""), 0)
        self.assertEqual(value_tokens({}), text_tokens("{}"))

    def test_value_tokens_handles_unserializable(self):
        self.assertGreater(value_tokens({"a": object()}), 0)


class TestInstructionCost(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_metadata_is_not_counted(self):
        """notes / why 是给人看的，不注入 prompt；算进来会鼓励把文档优化掉。"""
        asset = self.assets["flow.install"]
        base = instruction_tokens(asset)
        asset.notes = "非常长的说明" * 200
        asset.why.claim = "非常长的理由" * 200
        self.assertEqual(instruction_tokens(asset), base)

    def test_reads_and_expects_add_handle_charge(self):
        asset = Asset.from_dict({
            "id": "x", "kind": "flow", "action": {"tool": "t", "args": {}},
            "reads": ["a", "b"], "writes": ["c"], "expects": {"c": "ok"},
        })
        expected = BASE_PER_STEP + text_tokens("t") + value_tokens({}) + CHARGE_PER_HANDLE * 3
        self.assertEqual(instruction_tokens(asset), expected)


class TestVerdictUsesArea(unittest.TestCase):
    """步数会把"把全部背景一次注入"记成收益；面积不会。"""

    def test_inversion_steps_favor_one_area_favors_other(self):
        # 三轻步：步数多，但面积小
        light = _pa(d_area=-120.0, d_steps=-2.0)
        action, reason = verdict(light, _floor(5.0))
        self.assertEqual(action, "keep")
        self.assertIn("面积", reason)

    def test_saving_steps_but_costlier_area_is_cold(self):
        # 步数更少（-1），但面积更大（+80）→ 按步数该 keep，按面积该 cold
        pa = _pa(d_area=80.0, d_steps=-1.0)
        action, reason = verdict(pa, _floor(5.0))
        self.assertEqual(action, "cold")
        self.assertIn("面积", reason)

    def test_quality_still_outranks_area(self):
        pa = _pa(d_area=-500.0, d_steps=0.0, d_succ=-0.5)  # 删掉质量反而好
        action, _ = verdict(pa, _floor(5.0))
        self.assertEqual(action, "revert")

    def test_falls_back_to_steps_without_area_signal(self):
        pa = _pa(d_area=0.0, d_steps=2.0)
        action, reason = verdict(pa, _floor(5.0))
        self.assertEqual(action, "cold")
        self.assertIn("步", reason)


if __name__ == "__main__":
    unittest.main()

class TestContextIsNotDataVolume(unittest.TestCase):
    """面积量的是决策上下文，不是数据体积。"""

    def test_same_handles_same_cost_regardless_of_size(self):
        small = {"rows": [{"a": i} for i in range(3)]}
        big = {"rows": [{"a": i} for i in range(300)]}
        # 不是"完全相同"，而是"有界"：数据翻 100 倍，成本最多涨到封顶值。
        self.assertLessEqual(context_tokens(big), PREVIEW_CAP + 4)
        self.assertLess(context_tokens(big) / context_tokens(small), 5)

    def test_one_handle_is_bounded(self):
        huge = {"rows": [{"a": i, "b": "x" * 50} for i in range(2000)]}
        self.assertLessEqual(context_tokens(huge), PREVIEW_CAP + 4)

    def test_more_handles_still_cost_more(self):
        one = {"a": 1}
        many = {f"h{i}": i for i in range(10)}
        self.assertGreater(context_tokens(many), context_tokens(one))

    def test_absolute_paths_cost_the_same_regardless_of_length(self):
        """路径是标识符，不是数据：目录名多长不该影响面积。

        实测过：改用更长的沙箱目录后，同一路线的面积从 4057.5 抬到 4159.5。
        """
        short = context_of("C:/a/b")
        long = context_of("C:/" + "x" * 200 + "/y.csv")
        self.assertEqual(short, long)

    def test_plain_text_still_costs_more_when_longer(self):
        self.assertLess(context_of("hi"), context_of("hi" * 50))

    def test_context_of_is_monotone_but_capped(self):
        self.assertGreaterEqual(context_of({"x": "1"}), context_of(None))
        self.assertLessEqual(context_of({"x": "y" * 10000}), PREVIEW_CAP + 4)
