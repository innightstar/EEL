import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.isolation import (  # noqa: E402
    check_no_cross_talk,
    create,
    manifest,
)


class TestSandbox(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_each_attempt_gets_its_own_dir(self):
        a = create(self.root, "t1", 0)
        b = create(self.root, "t1", 1)
        self.assertNotEqual(a.workdir, b.workdir)
        (a.workdir / "x.txt").write_text("a", encoding="utf-8")
        self.assertFalse((b.workdir / "x.txt").exists(), "尝试之间不得共享文件")

    def test_different_tasks_are_isolated(self):
        a = create(self.root, "t1")
        b = create(self.root, "t2")
        (a.workdir / "report.xlsx").write_text("a", encoding="utf-8")
        self.assertEqual(b.snapshot(), set(), "别的任务看不到本任务的产物")

    def test_fresh_clears_only_its_own_dir(self):
        a = create(self.root, "t1")
        (a.workdir / "old.txt").write_text("old", encoding="utf-8")
        b = create(self.root, "t2")
        (b.workdir / "keep.txt").write_text("keep", encoding="utf-8")
        create(self.root, "t1")                       # 重建 t1
        self.assertFalse((a.workdir / "old.txt").exists())
        self.assertTrue((b.workdir / "keep.txt").exists(), "不得动别的任务")

    def test_task_id_is_sanitized(self):
        box = create(self.root, "a/b:c d")
        self.assertNotIn("/", box.task_id)
        self.assertNotIn(" ", box.task_id)

    def test_path_escape_is_refused(self):
        box = create(self.root, "t1")
        with self.assertRaises(PermissionError):
            box.resolve("../../evil.txt")

    def test_guard_pins_workdir(self):
        box = create(self.root, "t1")
        state = box.guard({"workdir": str(box.workdir), "phase": "x"})
        self.assertEqual(Path(state["workdir"]), box.workdir.resolve())
        self.assertEqual(state["phase"], "x")

    def test_guard_refuses_escaped_workdir(self):
        box = create(self.root, "t1")
        with self.assertRaises(PermissionError):
            box.guard({"workdir": str(self.root / "elsewhere")})

    def test_leaks_are_detected(self):
        box = create(self.root, "t1")
        box.mark_clean()
        (box.workdir / "mine.txt").write_text("ok", encoding="utf-8")
        self.assertEqual(box.leaks(), ["mine.txt"])

    def test_manifest_written(self):
        box = create(self.root, "t1")
        path = manifest(box, {"task": "x"})
        self.assertTrue(path.exists())
        self.assertIn("t1", path.read_text(encoding="utf-8"))


class TestCrossTalk(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_independent_sandboxes_pass(self):
        boxes = [create(self.root, f"t{i}") for i in range(3)]
        self.assertEqual(check_no_cross_talk(boxes), [])

    def test_overlapping_dirs_are_reported(self):
        a = create(self.root, "t1")
        b = create(self.root, "t1", 0)        # 同一个目录
        self.assertTrue(check_no_cross_talk([a, b]))


if __name__ == "__main__":
    unittest.main()
