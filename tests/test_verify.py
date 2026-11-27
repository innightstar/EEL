import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.runner import ExploreAgent, Runner  # noqa: E402
from eel.tools import StepOutcome, demo_toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402
from eel.verify import check_expects, describe_failures, validate_expects  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASK_A = {"id": "task-a", "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / uuid.uuid4().hex[:8]
    d.mkdir()
    return d


class TestCheckExpects(unittest.TestCase):
    def test_ok(self):
        ok, failures = check_expects({"build": "fixed"}, {"build": "fixed"})
        self.assertTrue(ok)
        self.assertEqual(failures, {})

    def test_mismatch_reports_actual_and_expected(self):
        ok, failures = check_expects({"build": "fixed"}, {"build": "broken"})
        self.assertFalse(ok)
        self.assertEqual(failures["build"]["expected"], "fixed")
        self.assertEqual(failures["build"]["actual"], "broken")
        self.assertIn("实际", failures["build"]["reason"])

    def test_missing_handle_is_mismatch(self):
        ok, failures = check_expects({"tests": "pass"}, {})
        self.assertFalse(ok)
        self.assertIsNone(failures["tests"]["actual"])
        self.assertIn("不存在", failures["tests"]["reason"])

    def test_type_mismatch_is_reported_not_silent(self):
        """`str(True) != "true"` 曾经静默不成立——现在必须报出双方类型。"""
        ok, failures = check_expects({"flag": "true"}, {"flag": True})
        self.assertFalse(ok)
        self.assertIn("bool", failures["flag"]["reason"])

    def test_new_syntax_is_accepted(self):
        ok, _ = check_expects({"all": ["tries < 3", "build == fixed"]},
                              {"tries": 2, "build": "fixed"})
        self.assertTrue(ok)
        ok, failures = check_expects({"any": ["tests == pass", "tests == skipped"]},
                                     {"tests": "fail"})
        self.assertFalse(ok)
        self.assertTrue(failures)

    def test_describe(self):
        self.assertIn("expected", describe_failures({"a": {"expected": 1, "actual": 2}}))


class TestStaticValidation(unittest.TestCase):
    """拼错的 handle 会变成永久失败，看起来和"工具坏了"一模一样。"""

    def test_shipped_assets_reference_real_handles(self):
        assets = AssetSet.load(NODES)
        known: set[str] = set(TASK_A["state"])
        for asset in assets:
            known.update(asset.writes)
            known.update(asset.reads)
        problems: list[str] = []
        for asset in assets:
            if asset.expects:
                problems.extend(validate_expects(asset.expects, known))
        self.assertEqual(problems, [], f"资产里有悬空断言：{problems}")

    def test_typo_is_caught_before_it_becomes_a_permanent_failure(self):
        problems = validate_expects({"bulid": "fixed"}, {"build"})
        self.assertEqual(len(problems), 1)
        self.assertIn("bulid", problems[0])


class TestPostconditionInRunner(unittest.TestCase):
    """核心断言：工具报 ok 但效应没发生 → 后置条件必须抓住它。"""

    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_silent_noop_is_caught(self):
        box = demo_toolbox()
        # 一个"假成功"的工具：返回 ok，但什么都没改变
        box.register("install", lambda state, args: StepOutcome(ok=True, note="reported success"))
        runner = Runner(
            self.assets,
            box,
            agent=ExploreAgent(waste_prob=0.0),
            run_dir=self.workdir / "runs",
            model_version="test",
            asset_set_commit="test",
        )
        res = runner.run(TASK_A, seed=0, max_steps=6)
        self.assertTrue(res.deviation, "假成功必须被后置条件变成可见的 deviation")

        records = read_trace(res.trace_path)
        failed = [r for r in records if r.deviation and r.postcondition_ok is False]
        self.assertTrue(failed, "应有一条 deviation 记录携带后置条件失败明细")
        self.assertIn("postcondition unmet", failed[0].deviation_reason)
        self.assertEqual(failed[0].postcondition_detail["build"]["actual"], "broken")

    def test_postcondition_passes_on_honest_tool(self):
        runner = Runner(
            self.assets,
            demo_toolbox(),
            agent=ExploreAgent(waste_prob=0.0),
            run_dir=self.workdir / "runs-ok",
            model_version="test",
            asset_set_commit="test",
        )
        res = runner.run(TASK_A, seed=0)
        self.assertFalse(res.deviation)
        records = read_trace(res.trace_path)
        self.assertTrue(any(r.postcondition_ok is True for r in records))


if __name__ == "__main__":
    unittest.main()
