import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.resume import Journal, resume_point  # noqa: E402


class TestJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "j.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_append_and_reload(self):
        j = Journal(self.path)
        j.append({"round": 0, "verdict": "accept", "area": 1773.0})
        j.append({"round": 1, "verdict": "reject", "area": 1773.0})
        again = Journal(self.path)
        self.assertEqual(len(again.rows), 2)
        self.assertEqual(again.last_round(), 1)

    def test_empty_journal(self):
        j = Journal(self.path)
        self.assertEqual(j.last_round(), -1)
        self.assertEqual(resume_point(j), 0)
        self.assertEqual(j.accepted(), [])

    def test_resume_point_is_next_round(self):
        j = Journal(self.path)
        for r in range(3):
            j.append({"round": r, "verdict": "accept"})
        self.assertEqual(resume_point(j), 3)

    def test_aborted_is_detected(self):
        j = Journal(self.path)
        j.append({"round": 0, "verdict": "accept"})
        j.append({"event": "aborted", "reason": "KeyboardInterrupt", "round": 0})
        again = Journal(self.path)
        self.assertIsNotNone(again.aborted())
        self.assertIn("KeyboardInterrupt", again.aborted()["reason"])
        self.assertIn("中断", again.describe())

    def test_torn_last_line_is_tolerated(self):
        """被强杀时会留下半行 JSON。不能因此读不出已有记录。"""
        j = Journal(self.path)
        j.append({"round": 0, "verdict": "accept"})
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write('{"round": 1, "verdict": "acc')     # 半行
        again = Journal(self.path)
        self.assertEqual(len(again.rows), 1)
        self.assertEqual(again.last_round(), 0)

    def test_accepted_only_counts_accepts(self):
        j = Journal(self.path)
        j.append({"round": 0, "verdict": "accept"})
        j.append({"round": 1, "verdict": "reject"})
        j.append({"round": 2, "verdict": "accept"})
        self.assertEqual(len(j.accepted()), 2)

    def test_rows_carry_timestamp(self):
        j = Journal(self.path)
        j.append({"round": 0})
        self.assertIn("at", j.rows[0])


if __name__ == "__main__":
    unittest.main()
