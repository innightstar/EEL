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
from eel.taskentry import TaskError, parse, run  # noqa: E402
from eel.tools import StepOutcome, Toolbox  # noqa: E402


def _assets(tmp: Path) -> AssetSet:
    """一条最小路线：写一个文件就算完成。"""
    flow = Asset(id="flow.write", kind=AssetKind.FLOW,
                 why=Rationale(claim="写文件是交付", evidence=["t"]),
                 action=Action("write"), reads=["workdir"], writes=["report"],
                 expects=["report exists"])
    route = Asset(id="route.t", kind=AssetKind.ROUTE,
                  why=Rationale(claim="单步路线", evidence=["t"]),
                  entry=Precondition(all_of=["phase == demo"]),
                  children=["flow.write"])
    return AssetSet(assets={"flow.write": flow, "route.t": route},
                    roots=["route.t"])


def _toolbox() -> Toolbox:
    box = Toolbox()

    def write(state, args):
        path = Path(state["workdir"]) / "report.txt"
        path.write_text("ok", encoding="utf-8")
        state["report"] = str(path)
        return StepOutcome(True, str(path))

    box.register("write", write)
    return box


class TestParse(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _raw(self, **kw):
        base = {"id": "t1", "task_class": "demo", "done": "report exists",
                "state": {"workdir": str(self.tmp)}}
        base.update(kw)
        return base

    def test_valid_task(self):
        spec, sandbox = parse(self._raw())
        self.assertEqual(spec.id, "t1")
        self.assertEqual(spec.task_class, "demo")
        self.assertIsNone(sandbox, "没有 sandbox_root 时不建沙箱")

    def test_missing_fields_name_them(self):
        with self.assertRaises(TaskError) as ctx:
            parse({"id": "x"})
        self.assertIn("task_class", str(ctx.exception))
        self.assertIn("最小形态", str(ctx.exception))

    def test_empty_id_refused(self):
        with self.assertRaises(TaskError):
            parse(self._raw(id="  "))

    def test_unparsable_done_refused_before_execution(self):
        with self.assertRaises(TaskError) as ctx:
            parse(self._raw(done="report exists AND"))
        self.assertIn("done", str(ctx.exception))

    def test_missing_workdir_refused(self):
        with self.assertRaises(TaskError) as ctx:
            parse(self._raw(state={"phase": "demo"}))
        self.assertIn("workdir", str(ctx.exception))

    def test_nonexistent_workdir_refused(self):
        with self.assertRaises(TaskError):
            parse(self._raw(state={"workdir": str(self.tmp / "nope")}))

    def test_sandbox_is_created_and_pins_workdir(self):
        spec, sandbox = parse(self._raw(), sandbox_root=self.tmp / "boxes")
        self.assertIsNotNone(sandbox)
        self.assertEqual(spec.workdir.resolve(), sandbox.workdir.resolve())

    def test_workdir_is_ignored_when_sandbox_root_given(self):
        """给了 sandbox_root 就由入口建目录，任务里的 workdir 不参与。"""
        spec, sandbox = parse(self._raw(state={"workdir": str(self.tmp)}),
                              sandbox_root=self.tmp / "boxes")
        self.assertEqual(spec.workdir.resolve(), sandbox.workdir.resolve())
        self.assertIn("ignored_workdir", spec.meta)


class TestRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.assets = _assets(self.tmp)
        self.box = _toolbox()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _task(self, **kw):
        base = {"id": "t1", "task_class": "demo", "done": "report exists",
                "state": {"workdir": str(self.tmp)}}
        base.update(kw)
        return base

    def test_valid_task_runs_to_done(self):
        out = run(self._task(), self.assets, self.box)
        self.assertEqual(out.status, "done")
        self.assertTrue(out.success)
        self.assertGreaterEqual(out.steps, 1)

    def test_invalid_task_is_refused_without_artifacts(self):
        out = run({"id": "bad"}, self.assets, self.box)
        self.assertEqual(out.status, "refused")
        self.assertIn("task_class", out.detail["reason"])
        self.assertFalse((self.tmp / "report.txt").exists(),
                         "拒绝必须发生在执行之前")

    def test_sandbox_root_isolates_each_task(self):
        out = run(self._task(id="t1"), self.assets, self.box,
                  sandbox_root=self.tmp / "boxes")
        self.assertEqual(out.status, "done")
        self.assertTrue((self.tmp / "boxes" / "t1" / "a000" / "report.txt").exists())

    def test_unknown_task_class_does_not_match_route(self):
        out = run(self._task(task_class="other"), self.assets, self.box)
        self.assertNotEqual(out.status, "done", "没有匹配路线时不该判 done")

    def test_outcome_reports_area(self):
        out = run(self._task(), self.assets, self.box)
        self.assertGreater(out.area, 0)


if __name__ == "__main__":
    unittest.main()
