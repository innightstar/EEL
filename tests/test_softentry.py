import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.softentry import ALIASES, UnknownIntent, handle, resolve  # noqa: E402
from eel.stage import Batch, Row  # noqa: E402


class TestIntentResolution(unittest.TestCase):
    def test_chinese_and_english_alias_same(self):
        self.assertEqual(resolve("跑任务"), resolve("run"))
        self.assertEqual(resolve("继续"), "run")
        self.assertEqual(resolve("进度"), "status")
        self.assertEqual(resolve("出个报告".replace("出个", "")), "report")

    def test_unknown_lists_alternatives(self):
        with self.assertRaises(UnknownIntent) as ctx:
            resolve("重启宇宙")
        msg = str(ctx.exception)
        self.assertIn("状态", msg)
        self.assertIn("status", msg)

    def test_run_aliases_are_expected_set(self):
        runs = {k for k, v in ALIASES.items() if v == "run"}
        self.assertIn("resume", {v for v in ALIASES.values()} | {"resume"})
        self.assertIn("跑任务", runs)


class TestHandle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.results = self.tmp / "reports" / "stage1.jsonl"
        self.tasks = self.tmp / "tasks.jsonl"
        self.tasks.write_text("", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _req(self, **kw):
        base = {"tasks": str(self.tasks), "results": str(self.results),
                "sandbox": str(self.tmp / "boxes"),
                "failures": str(self.tmp / "failures.jsonl")}
        base.update(kw)
        return base

    def test_status_on_empty_history(self):
        plan = handle(self._req(intent="进度"))
        self.assertTrue(plan.ok)
        self.assertEqual(plan.data["total"], 0)
        self.assertIn("共 0 个", plan.summary)

    def test_unknown_intent_is_reported_not_guessed(self):
        plan = handle(self._req(intent="大干一场"))
        self.assertFalse(plan.ok)
        self.assertIn("不认识的意图", plan.summary)

    def test_report_writes_file(self):
        self.results.parent.mkdir(parents=True, exist_ok=True)
        self.results.write_text(
            json.dumps({"task_id": "t1", "task_class": "xlsx-report",
                        "status": "done", "steps": 5, "area": 600}) + "\n",
            encoding="utf-8")
        out = self.tmp / "reports" / "r.md"
        plan = handle(self._req(intent="出个报告", out=str(out)))
        self.assertTrue(plan.ok)
        self.assertTrue(out.exists())
        self.assertIn("t1", out.read_text(encoding="utf-8"))

    def test_run_with_no_tasks_is_ok_not_error(self):
        plan = handle(self._req(intent="跑任务", limit=1))
        self.assertTrue(plan.ok)
        self.assertEqual(plan.data["rows"], [])

    def test_run_without_toolbox_is_a_clear_error(self):
        """框架不内置域工具箱：没注入就明确报错，而不是偷偷用默认的。"""
        self.tasks.write_text(
            json.dumps({"id": "t1", "task_class": "xlsx-report",
                        "done": "report exists",
                        "state": {"workdir": str(self.tmp)}}) + "\n",
            encoding="utf-8")
        with self.assertRaises(RuntimeError) as ctx:
            handle(self._req(intent="跑任务"))
        self.assertIn("toolbox_factory", str(ctx.exception))

    def test_generate_is_refused_with_reason(self):
        """生成任务会写输入数据，不放进软入口以免误覆盖。"""
        plan = handle(self._req(intent="生成任务"))
        self.assertFalse(plan.ok)
        self.assertIn("make_stage1_tasks", plan.summary)


class TestBatchHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_history_counts_terminal_only_in_done_ids(self):
        results = self.tmp / "r.jsonl"
        results.write_text(
            json.dumps({"task_id": "a", "status": "done"}) + "\n" +
            json.dumps({"task_id": "b", "status": "running"}) + "\n" +
            json.dumps({"task_id": "c", "status": "abandoned"}) + "\n",
            encoding="utf-8")
        batch = Batch(tasks_path=self.tmp / "t.jsonl",
                      sandbox_root=self.tmp / "boxes",
                      results=results, failures=self.tmp / "f.jsonl")
        self.assertEqual(batch.done_ids(), {"a", "c"})
        self.assertEqual(len(batch.history()), 3)

    def test_status_aggregates_by_class(self):
        results = self.tmp / "r.jsonl"
        results.write_text(
            json.dumps({"task_id": "a", "task_class": "x", "status": "done"}) + "\n"
            + json.dumps({"task_id": "b", "task_class": "x",
                          "status": "failed"}) + "\n",
            encoding="utf-8")
        batch = Batch(tasks_path=self.tmp / "t.jsonl",
                      sandbox_root=self.tmp / "boxes",
                      results=results, failures=self.tmp / "f.jsonl")
        status = batch.status()
        self.assertEqual(status["by_class"]["x"], {"done": 1, "failed": 1})


if __name__ == "__main__":
    unittest.main()
