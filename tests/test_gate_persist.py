import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.gate import Gate  # noqa: E402


class TestGatePersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "gate-history.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_remember_writes_through(self):
        gate = Gate(mode="off", history_path=self.path)
        gate.remember("甲：你好")
        self.assertTrue(self.path.exists())
        self.assertIn("甲：你好", self.path.read_text(encoding="utf-8"))

    def test_new_gate_loads_history(self):
        gate = Gate(mode="off", history_path=self.path)
        gate.remember("甲：第一句")
        gate.remember("乙：第二句")
        again = Gate(mode="off", history_path=self.path)
        self.assertEqual(again.history, ["甲：第一句", "乙：第二句"])
        self.assertEqual(again.recent_context(limit=5), ["甲：第一句"])

    def test_caps_at_100(self):
        gate = Gate(mode="off", history_path=self.path)
        for i in range(130):
            gate.remember(f"甲：第{i}句")
        self.assertEqual(len(gate.history), 100)
        again = Gate(mode="off", history_path=self.path)
        self.assertEqual(len(again.history), 100)
        self.assertIn("第129句", again.history[-1])

    def test_corrupt_file_ignored(self):
        self.path.write_text("{坏掉", encoding="utf-8")
        gate = Gate(mode="off", history_path=self.path)
        self.assertEqual(gate.history, [])

    def test_no_path_is_in_memory_only(self):
        gate = Gate(mode="off")
        gate.remember("甲：x")
        self.assertEqual(gate.history, ["甲：x"])

    def test_save_after_load_keeps_history(self):
        gate = Gate(mode="off", history_path=self.path)
        gate.remember("甲：保留")
        again = Gate(mode="off", history_path=self.path)
        again.save()
        third = Gate(mode="off", history_path=self.path)
        self.assertEqual(third.history, ["甲：保留"])


if __name__ == "__main__":
    unittest.main()
