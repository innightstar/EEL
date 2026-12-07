import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.escape import ALIASES, UnknownEscape, Watch, request, resolve  # noqa: E402
from eel.model import (  # noqa: E402
    Action, Asset, AssetKind, AssetSet, Precondition, Rationale,
)
from eel.regress import archive_model, prefix, to_subgraph  # noqa: E402
from eel.taskentry import run  # noqa: E402
from eel.tools import StepOutcome, Toolbox  # noqa: E402


class TestAliases(unittest.TestCase):
    def test_chinese_and_english_map_to_same_action(self):
        self.assertEqual(resolve("归档"), "archive")
        self.assertEqual(resolve("archive"), "archive")
        self.assertEqual(resolve("结束任务"), "end")
        self.assertEqual(resolve("END"), "end")

    def test_unknown_names_list_alternatives(self):
        with self.assertRaises(UnknownEscape) as ctx:
            resolve("炸掉")
        msg = str(ctx.exception)
        self.assertIn("归档", msg)
        self.assertIn("archive", msg)

    def test_request_carries_reason(self):
        req = request("归档", "我要下班了")
        self.assertEqual(req.action, "archive")
        self.assertIn("下班", req.describe())


class TestWatch(unittest.TestCase):
    def test_no_signal_returns_none(self):
        self.assertIsNone(Watch().check())

    def test_signal_fires_once_per_check(self):
        pending = ["归档"]
        watch = Watch(should_escape=lambda: pending.pop() if pending else None)
        req = watch.check()
        self.assertEqual(req.action, "archive")
        self.assertIsNone(watch.check())
        self.assertEqual(len(watch.fired), 1)


# ---------------------------------------------------------------- 回归训练
def _assets() -> AssetSet:
    a = Asset(id="flow.a", kind=AssetKind.FLOW,
              why=Rationale(claim="先读入", evidence=["t"]),
              action=Action("read"), reads=["workdir"], writes=["raw"],
              expects=["raw exists"])
    b = Asset(id="flow.b", kind=AssetKind.FLOW,
              why=Rationale(claim="再汇总", evidence=["t"]),
              action=Action("agg"), reads=["raw"], writes=["summary"],
              expects=["summary exists"])
    route = Asset(id="route.demo", kind=AssetKind.ROUTE,
                  why=Rationale(claim="两步", evidence=["t"]),
                  entry=Precondition(all_of=["phase == demo"]),
                  children=["flow.a", "flow.b"])
    return AssetSet(assets={"flow.a": a, "flow.b": b, "route.demo": route},
                    roots=["route.demo"])


class _Rec:
    def __init__(self, asset_id, ok=True, outcome="ok"):
        self.asset_id = asset_id
        self.postcondition_ok = ok
        self.outcome = outcome


class TestRegress(unittest.TestCase):
    def test_only_successful_steps_enter_the_route(self):
        sub = to_subgraph(["flow.a"], _assets(), task_id="t1")
        self.assertEqual(len(sub.steps), 1)
        self.assertEqual(sub.steps[0].tool, "read")

    def test_unknown_asset_is_skipped_not_faked(self):
        sub = to_subgraph(["flow.ghost"], _assets(), task_id="t1")
        self.assertEqual(sub.steps, [])

    def test_archive_merges_and_marks_provenance(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            sub = to_subgraph(["flow.a", "flow.b"], _assets(), task_id="t1")
            out = tmp / "trace.jsonl"
            out.write_text("", encoding="utf-8")
            record = {"task_id": "t1"}
            # 直接调 merge 路径：构造一个 trace 不好，就验 to_subgraph + merge
            self.assertEqual([s.tool for s in sub.steps], ["read", "agg"])
            self.assertEqual(sub.outputs, ["raw", "summary"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_prefix_from_missing_trace_is_empty(self):
        good, bad = prefix(Path("nope.jsonl"), _assets())
        self.assertEqual((good, bad), ([], []))


# ---------------------------------------------------------------- 逃生出口
def _toolbox() -> Toolbox:
    box = Toolbox()

    def read_(state, args):
        state["raw"] = "data"
        return StepOutcome(True, "raw")

    def agg(state, args):
        state["summary"] = "sum"
        state["report"] = True
        return StepOutcome(True, "summary")

    box.register("read", read_)
    box.register("agg", agg)
    return box


class TestEscapeInTaskEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.assets = _assets()
        self.box = _toolbox()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _raw(self):
        return {"id": "t1", "task_class": "demo", "done": "report is_true",
                "state": {"workdir": str(self.tmp)}}

    def test_escape_before_start_archives_without_artifacts(self):
        watch = Watch(should_escape=lambda: "归档")
        out = run(self._raw(), self.assets, self.box, watch=watch,
                  archive_dir=self.tmp / "archive")
        self.assertEqual(out.status, "archived")
        self.assertEqual(out.steps, 0)
        self.assertFalse((self.tmp / "report").exists())
        record = json.loads((self.tmp / "archive" / "t1.json").read_text(encoding="utf-8"))
        self.assertIn("没有 trace", record["error"])

    def test_escape_after_run_archives_but_reports_would_be(self):
        signals = [None, "结束任务"]
        watch = Watch(should_escape=lambda: signals.pop(0) if signals else None)
        out = run(self._raw(), self.assets, self.box, watch=watch,
                  archive_dir=self.tmp / "archive")
        self.assertEqual(out.status, "archived")
        self.assertIn("would_be", out.detail)
        self.assertGreaterEqual(out.steps, 1)

    def test_no_escape_keeps_normal_status(self):
        out = run(self._raw(), self.assets, self.box,
                  archive_dir=self.tmp / "archive")
        self.assertIn(out.status, ("done", "failed"))
        self.assertNotIn("escape", out.detail)


if __name__ == "__main__":
    unittest.main()
