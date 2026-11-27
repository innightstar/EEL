import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import Action  # noqa: E402
from eel.realm import (  # noqa: E402
    BROKEN,
    _run_check,
    classify,
    make_repo,
    real_assets,
    real_toolbox,
)


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"realm-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


class TestRealDomain(unittest.TestCase):
    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_each_defect_really_fails(self):
        for defect in BROKEN:
            repo = make_repo(self.root / defect, defect)
            ok, out = _run_check(repo)
            self.assertFalse(ok, f"{defect} 本该失败")
            self.assertIn(defect, classify(out), f"{defect} 的报错应被正确分类：{out[:80]}")

    def test_toolbox_fixes_all_three(self):
        box = real_toolbox()
        for defect in BROKEN:
            repo = make_repo(self.root / f"fix-{defect}", defect)
            state = {"phase": "fix", "repo": str(repo)}
            self.assertTrue(box.call(Action("diagnose"), state).ok, defect)
            self.assertEqual(state["cause"], defect)
            self.assertTrue(box.call(Action("patch"), state).ok, defect)
            self.assertTrue(box.call(Action("verify"), state).ok, defect)
            self.assertEqual(state["tests"], "pass")

    def test_verify_refuses_before_patch(self):
        repo = make_repo(self.root / "early", "wrong_result")
        box = real_toolbox()
        state = {"repo": str(repo)}
        out = box.call(Action("verify"), state)
        self.assertFalse(out.ok)
        self.assertIn("尚未修复", out.note)
        self.assertNotIn("tests", state)

    def test_no_bytecode_pollution(self):
        """真跑不能留下会让"修好了"看起来还是坏的缓存。"""
        repo = make_repo(self.root / "pyc", "wrong_result")
        _run_check(repo)  # 第一次：把坏版本编译一遍
        (repo / "calc.py").write_text(
            "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n",
            encoding="utf-8",
        )
        ok, out = _run_check(repo)
        self.assertTrue(ok, out)
        self.assertFalse((repo / "__pycache__").exists(), "不应写入 __pycache__")

    def test_assets_are_wired(self):
        assets = real_assets()
        route = assets["route.real-fix"]
        self.assertEqual(route.children,
                         ["flow.real-diagnose", "flow.real-patch", "flow.real-verify"])
        self.assertEqual(route.expects, {"tests": "pass"})
        for child in route.children:
            self.assertIn(child, assets)


if __name__ == "__main__":
    unittest.main()
