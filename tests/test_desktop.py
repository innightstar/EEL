import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import desktop  # noqa: E402


class TestParseKey(unittest.TestCase):
    def test_single_key(self):
        self.assertEqual(desktop.parse_key("enter"), [0x0D])

    def test_combo(self):
        keys = desktop.parse_key("ctrl+shift+s")
        self.assertEqual(keys, [0x11, 0x10, ord("S")])

    def test_letters_are_uppercased(self):
        self.assertEqual(desktop.parse_key("a"), [ord("A")])

    def test_unknown_key_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            desktop.parse_key("ctrl+不存在的键")
        self.assertIn("不认识", str(ctx.exception))

    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            desktop.parse_key("   ")


class TestClamp(unittest.TestCase):
    def test_negative_becomes_zero(self):
        x, y = desktop.clamp(-10, -20)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)

    def test_beyond_screen_is_clamped(self):
        width, height = desktop.screen_size()
        if width <= 0:
            self.skipTest("无屏幕信息")
        x, y = desktop.clamp(width + 500, height + 500)
        self.assertEqual((x, y), (width - 1, height - 1))


class TestDryRunDoesNothing(unittest.TestCase):
    """dry-run 不能真的动鼠标/键盘——这是"先看后动"的前提。"""

    def test_click_dry(self):
        result = desktop.click(10, 10, dry_run=True)
        self.assertTrue(result.ok)
        self.assertIn("dry-run", result.detail)

    def test_type_dry(self):
        result = desktop.type_text("你好", dry_run=True)
        self.assertIn("dry-run", result.detail)

    def test_key_dry(self):
        result = desktop.key("ctrl+s", dry_run=True)
        self.assertIn("dry-run", result.detail)

    def test_drag_dry(self):
        result = desktop.drag(0, 0, 100, 100, dry_run=True)
        self.assertIn("dry-run", result.detail)

    def test_scroll_dry(self):
        self.assertIn("dry-run", desktop.scroll(3, dry_run=True).detail)


class TestAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path("runs") / "_audit_probe.log"
        self.tmp.unlink(missing_ok=True)

    def tearDown(self):
        self.tmp.unlink(missing_ok=True)

    def test_writes_line(self):
        audit = desktop.Audit(self.tmp)
        audit.write("click", "100,100 ok=True")
        text = self.tmp.read_text(encoding="utf-8")
        self.assertIn("click", text)
        self.assertIn("100,100", text)

    def test_append_keeps_history(self):
        audit = desktop.Audit(self.tmp)
        audit.write("a", "1")
        audit.write("b", "2")
        self.assertEqual(len(self.tmp.read_text(encoding="utf-8").splitlines()), 2)

    def test_bad_path_does_not_raise(self):
        audit = desktop.Audit(Path("Z:/不存在的盘/x.log"))
        audit.write("x", "y")          # 不应抛异常
