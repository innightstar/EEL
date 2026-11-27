import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import assertlang  # noqa: E402
from assertlang import Atom, AssertionSyntaxError  # noqa: E402


def ok(obj, state=None, **kw):
    return assertlang.evaluate(assertlang.parse(obj), state or {}, **kw).ok


class TestParse(unittest.TestCase):
    def test_legacy_dict_is_equality(self):
        expr = assertlang.parse({"build": "fixed", "tests": "pass"})
        self.assertTrue(assertlang.evaluate(expr, {"build": "fixed", "tests": "pass"}).ok)

    def test_atom_text(self):
        self.assertEqual(assertlang.parse_atom("tests == pass"), Atom("tests", "==", "pass"))
        self.assertEqual(assertlang.parse_atom("n >= 3").value, 3)
        self.assertEqual(assertlang.parse_atom("n < 2.5").value, 2.5)

    def test_literal_typing(self):
        """`true` 必须变成 Python True——这正是我们踩过的坑。"""
        self.assertIs(assertlang.parse_atom("flag == true").value, True)
        self.assertIs(assertlang.parse_atom("flag == false").value, False)
        self.assertIsNone(assertlang.parse_atom("x == none").value)
        self.assertEqual(assertlang.parse_atom("x == 42").value, 42)
        self.assertEqual(assertlang.parse_atom("x == 'a b'").value, "a b")

    def test_in_list(self):
        atom = assertlang.parse_atom("build in (fixed, ok)")
        self.assertEqual(atom.value, ("fixed", "ok"))

    def test_all_any_not(self):
        self.assertTrue(ok({"all": ["a == 1", "b == 2"]}, {"a": 1, "b": 2}))
        self.assertTrue(ok({"any": ["a == 9", "b == 2"]}, {"a": 1, "b": 2}))
        self.assertTrue(ok({"not": "a == 9"}, {"a": 1}))

    def test_reserved_and_plain_keys_cannot_mix(self):
        with self.assertRaises(AssertionSyntaxError):
            assertlang.parse({"all": ["a == 1"], "b": 2})

    def test_bad_syntax_raises(self):
        for bad in ("", "x", "x ~~ 1", "x in 3", "x == "):
            with self.assertRaises(AssertionSyntaxError, msg=bad):
                assertlang.parse_atom(bad)

    def test_unary_ops_reject_right_value(self):
        with self.assertRaises(AssertionSyntaxError):
            Atom("x", "exists", 1)


class TestEvaluate(unittest.TestCase):
    def test_operators(self):
        state = {"n": 5, "s": "hello", "b": True, "z": None}
        self.assertTrue(ok("n == 5", state))
        self.assertTrue(ok("n != 4", state))
        self.assertTrue(ok("n < 6", state))
        self.assertTrue(ok("n <= 5", state))
        self.assertTrue(ok("n > 4", state))
        self.assertTrue(ok("n >= 5", state))
        self.assertTrue(ok("n in (3, 4, 5)", state))
        self.assertTrue(ok("n not_in (1, 2)", state))
        self.assertTrue(ok("s contains ell", state))
        self.assertTrue(ok("s matches ^he", state))
        self.assertTrue(ok("b is_true", state))
        # `absent` 的语义是"这个 handle 不存在"，不是"值是 None"
        self.assertTrue(ok("z == none", state))
        self.assertFalse(ok("z absent", state))
        self.assertTrue(ok("missing absent", state))
        self.assertTrue(ok("n exists", state))

    def test_bool_vs_string_is_caught_not_silent(self):
        """真 bug 回归：`flag == true` 曾经拿 True 和字符串 'true' 比，永远不成立。"""
        verdict = assertlang.evaluate(assertlang.parse_atom("flag == true"), {"flag": True})
        self.assertTrue(verdict.ok)
        # 反向：状态里是字符串 "true"，期望是布尔 → 必须失败并说明类型
        wrong = assertlang.evaluate(assertlang.parse_atom("flag == true"), {"flag": "true"})
        self.assertFalse(wrong.ok)
        self.assertIn("bool", wrong.first.reason)
        self.assertIn("str", wrong.first.reason)

    def test_type_mismatch_is_failure_with_reason(self):
        verdict = assertlang.evaluate(assertlang.parse_atom("n > 3"), {"n": "abc"})
        self.assertFalse(verdict.ok)
        self.assertIn("类型不可比", verdict.first.reason)

    def test_missing_handle_is_failure_with_reason(self):
        verdict = assertlang.evaluate(assertlang.parse_atom("tests == pass"), {})
        self.assertFalse(verdict.ok)
        self.assertIn("不存在", verdict.first.reason)
        self.assertEqual(verdict.first.handle, "tests")

    def test_dotted_path(self):
        self.assertTrue(ok("a.b == 3", {"a": {"b": 3}}))

    def test_artifacts_and_metrics_scopes(self):
        expr = assertlang.parse({"all": [
            {"all": []} if False else "tests == pass",
        ]})
        verdict = assertlang.evaluate(
            assertlang.Atom("report", "contains", "ok", assertlang.ARTIFACT),
            {}, artifacts={"report": "all ok"},
        )
        self.assertTrue(verdict.ok)
        verdict = assertlang.evaluate(
            assertlang.Atom("steps", ">=", 3, assertlang.METRIC),
            {}, metrics={"steps": 4},
        )
        self.assertTrue(verdict.ok)

    def test_all_reports_every_failure(self):
        verdict = assertlang.evaluate({"all": ["a == 1", "b == 2", "c == 3"]},
                                      {"a": 1, "b": 9, "c": 9})
        self.assertFalse(verdict.ok)
        self.assertEqual(len(verdict.failures), 2)

    def test_any_reports_attempts(self):
        verdict = assertlang.evaluate({"any": ["a == 1", "a == 2"]}, {"a": 3})
        self.assertFalse(verdict.ok)
        self.assertTrue(verdict.failures)

    def test_not_reports_why(self):
        verdict = assertlang.evaluate({"not": "a == 1"}, {"a": 1})
        self.assertFalse(verdict.ok)
        self.assertIn("不该成立", verdict.first.reason)


class TestValidate(unittest.TestCase):
    def test_unknown_handle_detected(self):
        """拼错的 handle 会变成永久失败——必须在写资产时抓住。"""
        problems = assertlang.validate(assertlang.parse({"bulid": "fixed"}), ["build"])
        self.assertEqual(len(problems), 1)
        self.assertIn("bulid", problems[0])

    def test_known_handles_pass(self):
        expr = assertlang.parse({"all": ["build == fixed", "tries < 3"]})
        self.assertEqual(assertlang.validate(expr, ["build", "tries"]), [])

    def test_dotted_prefix_is_allowed(self):
        expr = assertlang.parse({"a.b": 1})
        self.assertEqual(assertlang.validate(expr, ["a"]), [])

    def test_handles_in_walks_nested(self):
        expr = assertlang.parse({"all": ["a == 1"], "not": "b == 2"})
        self.assertEqual(set(assertlang.handles_in(expr)), {"a", "b"})


if __name__ == "__main__":
    unittest.main()
