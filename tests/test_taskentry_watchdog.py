import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import (  # noqa: E402
    Action, Asset, AssetKind, AssetSet, Precondition, Rationale,
)
from eel.taskentry import run  # noqa: E402
from eel.tools import StepOutcome, Toolbox  # noqa: E402
from eel.watchdog import Budget  # noqa: E402


def _assets() -> AssetSet:
    flow = Asset(id="flow.noop", kind=AssetKind.FLOW,
                 why=Rationale(claim="什么都不做", evidence=["t"]),
                 action=Action("noop"), reads=["workdir"], writes=[],
                 expects=["report exists"])
    route = Asset(id="route.demo", kind=AssetKind.ROUTE,
                  why=Rationale(claim="单步", evidence=["t"]),
                  entry=Precondition(all_of=["phase == demo"]),
                  children=["flow.noop"])
    return AssetSet(assets={"flow.noop": flow, "route.demo": route},
                    roots=["route.demo"])


def _toolbox() -> Toolbox:
    box = Toolbox()

    def noop(state, args):
        return StepOutcome(True, "没写入任何句柄")     # 成功但不推进

    box.register("noop", noop)
    return box


class TestWatchdogEndsTask(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _raw(self):
        return {"id": "t1", "task_class": "demo", "done": "report exists",
                "state": {"workdir": str(self.tmp)}}

    def test_stuck_task_ends_as_abandoned(self):
        """每步都 ok、但没有任何新句柄 → 必须被"无进展"停下，而不是跑满步数。"""
        out = run(self._raw(), _assets(), _toolbox(),
                  budget=Budget(max_steps=50, max_idle=3),
                  failure_log=self.tmp / "failures.jsonl")
        self.assertEqual(out.status, "abandoned")
        self.assertIn("no_progress", out.detail["watchdog"])

    def test_failure_is_recorded_with_reason(self):
        log = self.tmp / "failures.jsonl"
        run(self._raw(), _assets(), _toolbox(),
            budget=Budget(max_steps=50, max_idle=3), failure_log=log)
        row = json.loads(log.read_text(encoding="utf-8").strip())
        self.assertEqual(row["task_id"], "t1")
        self.assertIn("no_progress", row["reason"])

    def test_generous_budget_still_ends_by_step_limit(self):
        out = run(self._raw(), _assets(), _toolbox(),
                  budget=Budget(max_steps=4, max_idle=None),
                  failure_log=self.tmp / "f.jsonl")
        self.assertEqual(out.status, "abandoned")
        self.assertIn("step_limit", out.detail["watchdog"])

    def test_normal_task_is_not_marked_abandoned(self):
        """能正常完成的不能被看门狗误伤。"""
        box = Toolbox()

        def writes(state, args):
            state["report"] = True
            return StepOutcome(True, "ok")

        box.register("noop", writes)
        out = run(self._raw(), _assets(), box,
                  budget=Budget(max_steps=10, max_idle=3),
                  failure_log=self.tmp / "f.jsonl")
        self.assertEqual(out.status, "done")
        self.assertNotIn("watchdog", out.detail)


if __name__ == "__main__":
    unittest.main()
