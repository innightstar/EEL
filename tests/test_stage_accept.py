import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.stage import Batch, Row  # noqa: E402


class TestAcceptance(unittest.TestCase):
    """自述（status）与独立验收（accept）必须分开记（C6）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.results = self.tmp / "r.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, rows):
        self.results.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")

    def test_history_reads_accept_and_why(self):
        self._write([{"task_id": "a", "status": "done", "accept": True,
                      "why": "逐格一致"},
                     {"task_id": "b", "status": "done", "accept": False,
                      "why": "第 2 行第 2 列不符"},
                     {"task_id": "c", "status": "done"}])
        batch = Batch(tasks_path=self.tmp / "t.jsonl",
                      sandbox_root=self.tmp / "boxes",
                      results=self.results, failures=self.tmp / "f.jsonl")
        rows = batch.history()
        self.assertEqual([r.accept for r in rows], [True, False, None])
        self.assertEqual(rows[1].why, "第 2 行第 2 列不符")

    def test_unmeasured_is_not_counted_as_passed(self):
        """没有验收器的那些不能算"通过"——否则通过率会虚高。"""
        self._write([{"task_id": "a", "status": "done", "accept": True}])
        batch = Batch(tasks_path=self.tmp / "t.jsonl",
                      sandbox_root=self.tmp / "boxes",
                      results=self.results, failures=self.tmp / "f.jsonl")
        self._write([{"task_id": "a", "status": "done", "accept": True},
                     {"task_id": "b", "status": "done"}])
        s = batch.status()
        self.assertEqual(s["measured"], 1)
        self.assertEqual(s["accepted"], 1)

    def test_mismatch_is_counted(self):
        self._write([{"task_id": "a", "status": "done", "accept": True},
                     {"task_id": "b", "status": "done", "accept": False}])
        batch = Batch(tasks_path=self.tmp / "t.jsonl",
                      sandbox_root=self.tmp / "boxes",
                      results=self.results, failures=self.tmp / "f.jsonl")
        self.assertEqual(batch.status()["mismatched"], 1)

    def test_report_shows_three_state_verdict(self):
        self._write([{"task_id": "a", "status": "done", "accept": True},
                     {"task_id": "b", "status": "done", "accept": False},
                     {"task_id": "c", "status": "done"}])
        batch = Batch(tasks_path=self.tmp / "t.jsonl",
                      sandbox_root=self.tmp / "boxes",
                      results=self.results, failures=self.tmp / "f.jsonl")
        text = batch.report_markdown()
        self.assertIn("通过", text)
        self.assertIn("失败", text)
        self.assertIn("未测", text)

    def test_row_serialises_accept(self):
        row = Row(task_id="a", task_class="t", status="done", accept=False,
                  why="x")
        self.assertEqual(row.to_dict()["accept"], False)
        self.assertEqual(row.to_dict()["why"], "x")


if __name__ == "__main__":
    unittest.main()
