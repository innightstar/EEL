import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build, hotspots  # noqa: E402
from eel.feedback import RuleFeedback  # noqa: E402


def _brief(**kw):
    base = dict(
        task="demo",
        quality=1.0,
        options=[Option("plan-pro", "补齐计划"), Option("compress-1", "合并两步")],
    )
    base.update(kw)
    return build(**base)


class TestBrief(unittest.TestCase):
    def test_text_is_short_and_carries_the_decisions(self):
        brief = _brief(quality=0.4, gaps=["明细 第 2 行：实际 a0 ≠ 基准 a"],
                       area=814.5, steps=5, route=["a", "b", "c"],
                       area_by_asset={"a": 300, "b": 100},
                       rejects=[{"id": "compress-9", "why": "质量下降"}])
        text = brief.to_text()
        self.assertIn("0.40", text)
        self.assertIn("基准 a", text)
        self.assertIn("a -> b -> c", text)
        self.assertIn("成本热点", text)
        self.assertIn("最近被拒", text)
        # 简报的价值在"少"：不该把整份 trace 塞进来
        self.assertLess(len(text.splitlines()), 20)

    def test_hotspots_rank_by_share(self):
        ranked = hotspots({"a": 300, "b": 100, "c": 600}, top=2)
        self.assertEqual([h["asset"] for h in ranked], ["c", "a"])
        self.assertAlmostEqual(sum(h["share"] for h in ranked), 0.9)

    def test_empty_brief_is_still_readable(self):
        text = build("t", 0.0).to_text()
        self.assertIn("（空）", text)
        self.assertIn("无（可交付）", text)

    def test_expected_is_rendered(self):
        """`expected` 必须进简报。

        它曾经是"存在但从不渲染"的字段，后果是模型无法把选项和成本数据对上，
        选择退化成按位置取第一个——实测 6/6 稳定地选了**错**的那个。
        """
        brief = _brief(options=[Option("compress-1", "合并两步",
                                       "步数 8 → 7，约省 287 面积（占 33%）")])
        text = brief.to_text()
        self.assertIn("预期：", text)
        self.assertIn("287", text)

    def test_expected_survives_roundtrip(self):
        brief = build("t", 1.0, options=[Option("c1", "合并", "省 100 面积")])
        again = type(brief).from_dict(brief.to_dict())
        self.assertEqual(again.options[0].expected, "省 100 面积")
        self.assertIn("省 100 面积", again.to_text())

    def test_empty_expected_adds_no_clutter(self):
        text = build("t", 1.0, options=[Option("c1", "合并")]).to_text()
        self.assertNotIn("预期：", text)


    def test_rich_renders_option_meta(self):
        """元信息是决策的原材料，必须进简报。

        实测：极简简报下模型正确率 40%，带元信息 100%（+34% prompt tokens）。
        两次的**一致率都是 100%**——所以只看一致率会以为两者一样好。
        """
        o = Option("compress-3", "合并汇总与排行", assets=["flow.pivot", "flow.agg"],
                   steps_before=5, steps_after=4, delta_area=-340,
                   delta_quality=0.0, reversible=True,
                   provenance="why.claim「汇总需先行」；证据 2 条",
                   trials=1, outcome="上次质量持平", risk="排行依赖汇总顺序")
        text = build("t", 1.0, options=[o]).to_text(rich=True)
        for token in ("触及：flow.pivot", "步数：5 → 4", "Δ面积 -340",
                      "Δ质量 +0.00", "可逆", "出处：why.claim",
                      "历史：试过 1 次", "风险：排行依赖汇总顺序"):
            self.assertIn(token, text)

    def test_minimal_hides_option_meta(self):
        o = Option("compress-3", "合并汇总与排行", assets=["flow.pivot"],
                   delta_area=-340, reversible=True, risk="x")
        text = build("t", 1.0, options=[o]).to_text(rich=False)
        self.assertNotIn("触及：", text)
        self.assertNotIn("Δ面积", text)
        self.assertNotIn("风险：", text)
        self.assertIn("compress-3", text)

    def test_option_without_meta_renders_cleanly(self):
        """没有元信息时不该出现空字段噪音。"""
        text = build("t", 1.0, options=[Option("c1", "合并两步")]).to_text(rich=True)
        self.assertNotIn("触及：", text)
        self.assertNotIn("历史：", text)
        self.assertNotIn("预期：", text)

    def test_irreversible_is_flagged_loudly(self):
        o = Option("c1", "合并写出", reversible=False)
        self.assertIn("不可逆", build("t", 1.0, options=[o]).to_text(rich=True))


    def test_no_silent_truncation(self):
        """默认不截断任何条目——截断会**悄悄改变事实**。"""
        brief = build("t", 0.5, gaps=[f"g{i}" for i in range(8)],
                      area_by_asset={f"a{i}": 100 - i for i in range(8)})
        text = brief.to_text()
        for i in range(8):
            self.assertIn(f"g{i}", text)
            self.assertIn(f"a{i}", text)
        self.assertNotIn("未显示", text)

    def test_explicit_limit_reports_omissions(self):
        """真要控制体积时，必须自报"另有 N 条未显示"。"""
        brief = build("t", 0.5, gaps=[f"g{i}" for i in range(8)])
        text = brief.to_text(limit=3)
        self.assertIn("另有 5 条未显示", text)
        self.assertNotIn("g7", text)

    def test_hotspots_are_not_capped_at_source(self):
        """`hotspots()` 曾经默认只取前 3 个——那是源头失真，第 4 个可能是关键。"""
        from eel.brief import hotspots

        ranked = hotspots({f"a{i}": 100 - i for i in range(10)})
        self.assertEqual(len(ranked), 10)

    def test_full_rationale_is_kept(self):
        """选项描述曾被截到 40/60 字，判别信息常在尾部。"""
        long = "合并「加载」与「校验」两步，" + "并保留区域字段的原始顺序，" * 6
        text = build("t", 1.0, options=[Option("c1", long)]).to_text()
        self.assertIn(long, text)


class TestRuleFeedback(unittest.TestCase):
    def setUp(self):
        self.agent = RuleFeedback()

    def test_incomplete_quality_picks_the_plan(self):
        fb = self.agent.propose(_brief(quality=0.4))
        self.assertEqual(fb.choice, "plan-pro")
        self.assertFalse(fb.escalate)

    def test_incomplete_without_options_escalates(self):
        fb = self.agent.propose(_brief(quality=0.4, options=[]))
        self.assertIsNone(fb.choice)
        self.assertTrue(fb.escalate, "没得选时应当升级，而不是硬试")

    def test_deliverable_prefers_compression(self):
        fb = self.agent.propose(_brief(quality=1.0))
        self.assertEqual(fb.choice, "compress-1")

    def test_rejected_options_are_not_reproposed(self):
        fb = self.agent.propose(_brief(quality=1.0,
                                       rejects=[{"id": "compress-1", "why": "无收益"}]))
        self.assertIsNone(fb.choice, "被拒过的候选不该原样重提")

    def test_converged_when_nothing_left(self):
        fb = self.agent.propose(_brief(quality=1.0, options=[]))
        self.assertIsNone(fb.choice)
        self.assertFalse(fb.escalate, "已经可交付，不是失败，是收敛")

    def test_budget_can_disable_compression(self):
        fb = self.agent.propose(_brief(quality=1.0, budget={"compress": False}))
        self.assertIsNone(fb.choice)


class TestSoftLinkBoundary(unittest.TestCase):
    """Agent 只能提，不能判——这条边界必须被钉住。"""

    def test_feedback_has_no_verdict_field(self):
        from eel.feedback import Feedback

        fields = set(Feedback.__dataclass_fields__)
        self.assertNotIn("verdict", fields)
        self.assertNotIn("accept", fields)
        # 它只能表达"选谁"和"要不要升级"
        self.assertEqual(fields, {"choice", "why", "escalate"})

    def test_rule_feedback_does_not_import_adjudication(self):
        text = (ROOT / "eel" / "feedback.py").read_text(encoding="utf-8")
        self.assertNotIn("from .intake import", text)
        self.assertNotIn("adjudicate(", text)


if __name__ == "__main__":
    unittest.main()
