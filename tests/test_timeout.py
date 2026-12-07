import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import (  # noqa: E402
    Action, Asset, AssetKind, AssetSet, Precondition, Rationale,
)
from eel.runner import Runner  # noqa: E402
from eel.timeout import Policy, StepTimer, requests_from  # noqa: E402
from eel.tools import StepOutcome, Toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402


class TestPolicy(unittest.TestCase):
    def test_default_per_tool(self):
        p = Policy(default_s=60, tools={"pivot": 120})
        self.assertEqual(p.default_for("pivot"), 120)
        self.assertEqual(p.default_for("unknown"), 60)

    def test_model_request_within_bounds_is_honoured(self):
        p = Policy(default_s=60, min_s=1, max_s=1800, tools={"pivot": 60})
        seconds, note = p.resolve("pivot", 300, "全量数据")
        self.assertEqual(seconds, 300)
        self.assertIn("模型请求", note)
        self.assertIn("全量数据", note)

    def test_request_above_max_is_clamped(self):
        p = Policy(min_s=1, max_s=600)
        seconds, note = p.resolve("t", 99999)
        self.assertEqual(seconds, 600)
        self.assertIn("钳到", note)

    def test_request_below_min_is_clamped(self):
        p = Policy(min_s=5, max_s=600)
        seconds, _ = p.resolve("t", 0.1)
        self.assertEqual(seconds, 5)

    def test_zero_or_negative_is_rejected_not_skipped(self):
        """请求 0 等于"不要超时"，必须拒绝并回落到默认值。"""
        p = Policy(default_s=60, min_s=1, max_s=600)
        seconds, note = p.resolve("t", 0)
        self.assertEqual(seconds, 60)
        self.assertIn("忽略", note)

    def test_no_request_means_default_silently(self):
        p = Policy(default_s=42)
        self.assertEqual(p.resolve("t"), (42.0, ""))

    def test_missing_reason_is_flagged(self):
        p = Policy(default_s=60, min_s=1, max_s=600)
        _, note = p.resolve("t", 120)
        self.assertIn("未给理由", note)

    def test_load_from_file(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "t.json"
            path.write_text('{"default_s": 30, "min_s": 2, "max_s": 99,'
                            ' "tools": {"pivot": 77}}', encoding="utf-8")
            p = Policy.load(path)
            self.assertEqual(p.default_for("pivot"), 77)
            self.assertEqual(p.min_s, 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestStepTimer(unittest.TestCase):
    def test_measures_with_injected_clock(self):
        now = [100.0]
        timer = StepTimer(clock=lambda: now[0])
        timer.start("s1", 5.0)
        now[0] = 103.0
        self.assertFalse(timer.exceeded())
        now[0] = 106.0
        self.assertTrue(timer.exceeded())
        self.assertIn("超时", timer.describe())


class TestRequestsFromTask(unittest.TestCase):
    def test_parses_seconds_and_reason(self):
        task = {"step_timeouts": {"f1": {"seconds": 120, "reason": "大表"},
                                  "f2": 30}}
        parsed = requests_from(task)
        self.assertEqual(parsed["f1"]["seconds"], 120)
        self.assertEqual(parsed["f1"]["reason"], "大表")
        self.assertEqual(parsed["f2"]["seconds"], 30)

    def test_absent_gives_empty(self):
        self.assertEqual(requests_from({}), {})


# ---------------------------------------------------------------- 端到端
def _assets(slow: bool) -> AssetSet:
    flow = Asset(id="flow.slow" if slow else "flow.fast",
                 kind=AssetKind.FLOW,
                 why=Rationale(claim="一步", evidence=["t"]),
                 action=Action("sleep" if slow else "quick"),
                 reads=["workdir"], writes=["report"],
                 expects=["report exists"])
    route = Asset(id="route.demo", kind=AssetKind.ROUTE,
                  why=Rationale(claim="单步", evidence=["t"]),
                  entry=Precondition(all_of=["phase == demo"]),
                  children=[flow.id])
    return AssetSet(assets={flow.id: flow, "route.demo": route},
                    roots=["route.demo"])


def _toolbox(delay: float) -> Toolbox:
    box = Toolbox()

    def sleep(state, args):
        time.sleep(delay)
        state["report"] = True
        return StepOutcome(True, "ok")

    def quick(state, args):
        state["report"] = True
        return StepOutcome(True, "ok")

    box.register("sleep", sleep)
    box.register("quick", quick)
    return box


class TestTimeoutInRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _task(self, **kw):
        base = {"id": "t1", "task_class": "demo", "done": "report exists",
                "state": {"phase": "demo", "workdir": str(self.tmp)}}
        base.update(kw)
        return base

    def test_slow_step_exceeding_budget_fails(self):
        policy = Policy(default_s=0.05, min_s=0.01, max_s=10,
                        tools={"sleep": 0.05})
        runner = Runner(_assets(True), _toolbox(0.15), run_dir=self.tmp / "tr",
                        timeout_policy=policy)
        res = runner.run(self._task(), seed=0)
        self.assertFalse(res.success, "超时应当判失败")
        records = read_trace(res.trace_path)
        self.assertTrue(any(r.duration_ms >= 100 for r in records))

    def test_model_can_raise_the_budget(self):
        """同一个慢步骤，模型请求更大预算后就应当通过。"""
        policy = Policy(default_s=0.05, min_s=0.01, max_s=10,
                        tools={"sleep": 0.05})
        runner = Runner(_assets(True), _toolbox(0.15), run_dir=self.tmp / "tr",
                        timeout_policy=policy)
        res = runner.run(self._task(step_timeouts={
            "flow.slow": {"seconds": 5, "reason": "这一步本来就要跑很久"}
        }), seed=0)
        self.assertTrue(res.success)

    def test_override_is_recorded_in_trace(self):
        policy = Policy(default_s=0.05, min_s=0.01, max_s=10,
                        tools={"sleep": 0.05})
        runner = Runner(_assets(True), _toolbox(0.15), run_dir=self.tmp / "tr",
                        timeout_policy=policy)
        res = runner.run(self._task(step_timeouts={
            "flow.slow": {"seconds": 5, "reason": "已知慢步"}}), seed=0)
        detail = [r.postcondition_detail for r in read_trace(res.trace_path)
                  if r.asset_id == "flow.slow"]
        self.assertTrue(any("_timeout" in (d or {}) for d in detail))


if __name__ == "__main__":
    unittest.main()
