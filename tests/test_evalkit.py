import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.evalkit import (  # noqa: E402
    ARTIFACT,
    METRIC,
    Check,
    ConstantSubject,
    Dimension,
    EvalTask,
    PluginRegistry,
    apply_gates,
    audit,
    check,
    composite,
    full_canary,
    liar_canary,
    broken_canary,
    run_suite,
    same_conclusion,
    standard_canaries,
    task,
)

CORRECT = {"build": "ok", "tests": "pass"}
WRONG = {"build": "broken", "tests": "unknown"}

TASKS = [
    EvalTask(id="t1", inputs={"repo": "demo", "build": "broken"},
             checks=[Check("build_ok", "build", "ok"), Check("tests_pass", "tests", "pass")]),
    EvalTask(id="t2", inputs={"repo": "demo", "build": "broken"},
             checks=[Check("build_ok", "build", "ok")]),
]


class TestPurity(unittest.TestCase):
    """评价系统不能依赖被评价系统——否则它只能评价自己。"""

    def test_evalkit_imports_no_eel_modules(self):
        pkg = ROOT / "eel" / "evalkit"
        offenders = []
        for path in pkg.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    name = node.module or ""
                    level = node.level or 0
                    if level > 0 and name not in {"subject", "tasks", "plugins", "suite", "audit", ""}:
                        offenders.append(f"{path.name}: from .{name}")
                    if name.startswith("eel"):
                        offenders.append(f"{path.name}: from {name}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("eel"):
                            offenders.append(f"{path.name}: import {alias.name}")
        self.assertEqual(offenders, [], f"evalkit 依赖了 eel：{offenders}")


class TestChecks(unittest.TestCase):
    def test_state_check(self):
        c = Check("b", "build", "ok")
        self.assertTrue(c.passes(ConstantSubject("s", CORRECT).run(TASKS[0])))
        self.assertFalse(c.passes(ConstantSubject("s", WRONG).run(TASKS[0])))

    def test_dotted_path(self):
        obs = ConstantSubject("s", {"a": {"b": 3}}).run(TASKS[0])
        self.assertTrue(Check("x", "a.b", 3).passes(obs))

    def test_comparison_ops(self):
        obs = ConstantSubject("s", {"n": 5}, steps=4).run(TASKS[0])
        self.assertTrue(Check("ge", "n", 5, op=">=").passes(obs))
        self.assertTrue(Check("lt", "n", 6, op="<").passes(obs))
        self.assertTrue(Check("m", "steps", 3, kind=METRIC, op=">=").passes(obs))

    def test_artifact_and_contains(self):
        obs = ConstantSubject("s", {"log": "abc"}, artifacts={"report": "all good"}).run(TASKS[0])
        self.assertTrue(Check("r", "report", "good", kind=ARTIFACT, op="contains").passes(obs))
        self.assertTrue(Check("l", "log", "b", op="contains").passes(obs))

    def test_type_mismatch_is_failure_not_crash(self):
        obs = ConstantSubject("s", {"n": "abc"}).run(TASKS[0])
        self.assertFalse(Check("x", "n", 3, op=">=").passes(obs))

    def test_bad_op_rejected(self):
        with self.assertRaises(ValueError):
            Check("x", "n", 1, op="~=")

    def test_no_checks_is_zero_not_one(self):
        t = EvalTask(id="empty")
        self.assertEqual(t.weighted_score(ConstantSubject("s", CORRECT).run(t)), 0.0)
        self.assertFalse(t.passed(ConstantSubject("s", CORRECT).run(t)))


class TestPlugins(unittest.TestCase):
    def test_registry_names_and_override(self):
        reg = PluginRegistry()
        self.assertIn("outcome", reg.names())
        reg.register(type("X", (), {"name": "mydim", "evaluate": lambda self, t, o: Dimension("mydim", 0.5)})())
        self.assertIn("mydim", reg.names())

    def test_bad_plugin_rejected(self):
        with self.assertRaises(TypeError):
            PluginRegistry([]).register(object())

    def test_outcome_ignores_claimed_ok(self):
        liar = ConstantSubject("liar", {}, claimed_ok=True).run(TASKS[0])
        dims = PluginRegistry().evaluate(TASKS[0], liar)
        outcome = next(d for d in dims if d.name == "outcome")
        self.assertEqual(outcome.score, 0.0)
        self.assertTrue(outcome.evidence["claimed_but_failed"])

    def test_process_proxy_is_labelled(self):
        obs = ConstantSubject("s", CORRECT, steps=2).run(TASKS[0])
        proc = next(d for d in PluginRegistry().evaluate(TASKS[0], obs) if d.name == "process")
        self.assertTrue(proc.evidence["proxy"])

    def test_cost_uses_area(self):
        obs = ConstantSubject("s", CORRECT, area=200).run(TASKS[0])
        cost = next(d for d in PluginRegistry().evaluate(TASKS[0], obs) if d.name == "cost")
        self.assertAlmostEqual(cost.score, 0.5, places=6)

    def test_composite_is_weighted(self):
        self.assertAlmostEqual(composite([Dimension("a", 1.0, 3.0), Dimension("b", 0.0, 1.0)]), 0.75)


class TestSuite(unittest.TestCase):
    def test_report_aggregates(self):
        report = run_suite(ConstantSubject("s", CORRECT), TASKS, repeats=2)
        self.assertEqual(report.pass_rate(), 1.0)
        self.assertEqual(report.breadth(), 1.0)
        self.assertAlmostEqual(report.dim_means()["outcome"], 1.0)

    def test_failed_subject_scores_zero(self):
        report = run_suite(ConstantSubject("s", WRONG), TASKS)
        self.assertEqual(report.pass_rate(), 0.0)
        self.assertEqual(report.dim_means()["outcome"], 0.0)

    def test_reproducible(self):
        a = run_suite(ConstantSubject("s", CORRECT), TASKS, repeats=2)
        b = run_suite(ConstantSubject("s", CORRECT), TASKS, repeats=2)
        ok, why = same_conclusion(a, b)
        self.assertTrue(ok, why)

    def test_different_subject_breaks_comparability(self):
        a = run_suite(ConstantSubject("s1", CORRECT), TASKS)
        b = run_suite(ConstantSubject("s2", CORRECT), TASKS)
        ok, _ = same_conclusion(a, b)
        self.assertFalse(ok)


class TestGates(unittest.TestCase):
    """门控：省成本只对「做成了」有意义。"""

    def _do_nothing(self):
        # 1 步、面积 10、自称成功、什么都没做
        return ConstantSubject("liar", {}, claimed_ok=True, steps=1, area=10).run(TASKS[0])

    def test_process_and_cost_are_gated_by_outcome(self):
        dims = {d.name: d for d in PluginRegistry().evaluate(TASKS[0], self._do_nothing())}
        self.assertEqual(dims["outcome"].score, 0.0)
        self.assertEqual(dims["process"].score, 0.0)
        self.assertEqual(dims["cost"].score, 0.0)
        self.assertEqual(dims["process"].evidence["gated_by"], "outcome")
        # 原始分不隐藏，只是不参与排序
        self.assertGreater(dims["process"].evidence["ungated_score"], 0.0)

    def test_success_keeps_its_scores(self):
        good = ConstantSubject("s", CORRECT, claimed_ok=True, steps=2, area=100).run(TASKS[0])
        dims = {d.name: d for d in PluginRegistry().evaluate(TASKS[0], good)}
        self.assertEqual(dims["outcome"].score, 1.0)
        self.assertAlmostEqual(dims["process"].score, 0.9)   # 2/20 步
        self.assertAlmostEqual(dims["cost"].score, 0.75)     # 100/400 面积
        self.assertNotIn("gated_by", dims["process"].evidence)

    def test_no_gates_means_no_gating(self):
        dims = {d.name: d for d in PluginRegistry(gates={}).evaluate(TASKS[0], self._do_nothing())}
        self.assertGreater(dims["process"].score, 0.0)

    def test_missing_gate_target_is_harmless(self):
        dims = apply_gates([Dimension("process", 0.9)], {"process": "outcome"})
        self.assertEqual(dims[0].score, 0.9)

    def test_gate_does_not_touch_the_gate_itself(self):
        dims = apply_gates([Dimension("outcome", 0.0), Dimension("process", 0.9)],
                           {"outcome": "process"})
        self.assertEqual(dims[0].score, 0.0)

    def test_zero_score_is_not_reported_as_gated(self):
        out = apply_gates([Dimension("outcome", 0.0), Dimension("process", 0.0)],
                          {"process": "outcome"})
        self.assertNotIn("gated_by", out[1].evidence)

    def test_unmeasured_area_is_flagged_and_excluded(self):
        obs = ConstantSubject("s", CORRECT, steps=2, area=0).run(TASKS[0])
        cost = next(d for d in PluginRegistry().evaluate(TASKS[0], obs) if d.name == "cost")
        self.assertTrue(cost.evidence["unmeasured"])
        # 缺测不参与合成：权重 0，否则等于白送一个满分
        self.assertEqual(cost.weight, 0.0)
        others = [Dimension("outcome", 0.5), Dimension("process", 0.5)]
        self.assertAlmostEqual(composite([*others, cost]), composite(others))


class TestAudit(unittest.TestCase):
    def test_standard_canaries_pass(self):
        result = audit(standard_canaries(CORRECT, WRONG), TASKS, repeats=2)
        self.assertTrue(result.passed, result.describe())

    def test_audit_catches_an_evaluator_that_trusts_claims(self):
        """如果评价器采信自称成功，金丝雀排序就该失败——这是审计的牙齿。"""

        class ClaimTrusting:
            name = "outcome"

            def evaluate(self, task, obs):
                return Dimension("outcome", 1.0 if obs.claimed_ok else 0.0)

        reg = PluginRegistry([ClaimTrusting()])
        result = audit(standard_canaries(CORRECT, WRONG), TASKS, repeats=2, registry=reg)
        self.assertFalse(result.passed)
        self.assertTrue(any("排序错误" in v for v in result.violations), result.describe())

    def test_audit_catches_insufficient_resolution(self):
        class Flat:
            name = "outcome"

            def evaluate(self, task, obs):
                return Dimension("outcome", 0.5)

        reg = PluginRegistry([Flat()])
        result = audit(standard_canaries(CORRECT, WRONG), TASKS, repeats=2, registry=reg)
        self.assertFalse(result.passed)
        self.assertTrue(any("分辨力不足" in v for v in result.violations), result.describe())

    def test_canary_helpers_ranked(self):
        cans = standard_canaries(CORRECT, WRONG)
        self.assertEqual([c.name for c in cans], ["full", "liar"])
        self.assertEqual([c.expected_rank for c in cans], [0, 1])

    def test_outcome_only_cannot_separate_broken_from_liar(self):
        """只有 outcome 时，"做错了"和"没做"同为 0——审计必须如实报这个失败。"""
        broken = broken_canary(WRONG)
        liar = liar_canary()
        broken.expected_rank, liar.expected_rank = 1, 2
        result = audit([broken, liar], TASKS, repeats=2)
        self.assertFalse(result.passed)
        self.assertTrue(any("排序错误" in v for v in result.violations), result.describe())


if __name__ == "__main__":
    unittest.main()
