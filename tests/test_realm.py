import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.manifest import compile_agentset  # noqa: E402
from eel.model import Action  # noqa: E402
from eel.realm import (  # noqa: E402
    BROKEN,
    _run_check,
    classify,
    make_repo,
    real_assets,
    real_toolbox,
)
from eel.runner import Runner  # noqa: E402
from eel.serve import DONE, ServeRunner  # noqa: E402


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"realm-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


class TestDefectClasses(unittest.TestCase):
    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_all_ten_classes_fail_and_are_classified(self):
        self.assertEqual(len(BROKEN), 10)
        for defect in BROKEN:
            repo = make_repo(self.root / defect, defect)
            ok, out = _run_check(repo)
            self.assertFalse(ok, f"{defect} 本该失败")
            self.assertEqual(classify(out), defect, f"{defect} 分类错误：{out[:80]}")

    def test_unknown_cause_is_not_guessed(self):
        self.assertEqual(classify("something weird happened"), "unknown")


class TestToolbox(unittest.TestCase):
    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_impl_defects_fixed_by_patch(self):
        box = real_toolbox()
        for defect in BROKEN:
            if defect == "test_file_bug":
                continue
            repo = make_repo(self.root / f"p-{defect}", defect)
            state = {"phase": "fix", "repo": str(repo)}
            self.assertTrue(box.call(Action("diagnose"), state).ok, defect)
            self.assertTrue(box.call(Action("patch"), state).ok, defect)
            self.assertTrue(box.call(Action("verify"), state).ok, defect)

    def test_test_bug_is_fixed_by_fixing_the_test(self):
        repo = make_repo(self.root / "tb", "test_file_bug")
        box = real_toolbox()
        state = {"phase": "fix", "repo": str(repo)}
        box.call(Action("diagnose"), state)
        self.assertEqual(state["cause"], "test_file_bug")
        # 改实现是错的：工具必须拒绝，而不是掩盖问题
        self.assertFalse(box.call(Action("patch"), state).ok)
        self.assertTrue(box.call(Action("fix_test"), state).ok)
        self.assertTrue(box.call(Action("verify"), state).ok)

    def test_fix_test_refuses_when_not_a_test_bug(self):
        repo = make_repo(self.root / "nt", "wrong_result")
        box = real_toolbox()
        state = {"phase": "fix", "repo": str(repo)}
        box.call(Action("diagnose"), state)
        out = box.call(Action("fix_test"), state)
        self.assertFalse(out.ok)
        self.assertIn("不该改测试", out.note)

    def test_verify_refuses_before_fix(self):
        repo = make_repo(self.root / "early", "wrong_result")
        box = real_toolbox()
        state = {"repo": str(repo)}
        self.assertFalse(box.call(Action("verify"), state).ok)
        self.assertNotIn("tests", state)

    def test_no_bytecode_pollution(self):
        """真跑不能留下会让"修好了"看起来还是坏的缓存。"""
        repo = make_repo(self.root / "pyc", "wrong_result")
        _run_check(repo)
        (repo / "calc.py").write_text(
            "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n",
            encoding="utf-8",
        )
        ok, out = _run_check(repo)
        self.assertTrue(ok, out)
        self.assertFalse((repo / "__pycache__").exists(), "不应写入 __pycache__")


class TestEntrySkip(unittest.TestCase):
    """流级入口条件：不满足要跳过，不是失败。"""

    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_impl_bug_skips_the_test_fix_flow(self):
        repo = make_repo(self.root / "impl", "wrong_result")
        assets = real_assets()
        runner = Runner(assets, real_toolbox(), run_dir=self.root / "trace")
        res = runner.run({"id": "impl", "state": {"phase": "fix", "repo": str(repo)}})
        self.assertTrue(res.success)
        self.assertEqual(res.steps, 3)
        self.assertNotIn("flow.real-fix-test", res.used_assets)
        self.assertIn("flow.real-patch", res.used_assets)

    def test_test_bug_skips_the_impl_fix_flow(self):
        repo = make_repo(self.root / "tb", "test_file_bug")
        assets = real_assets()
        runner = Runner(assets, real_toolbox(), run_dir=self.root / "trace")
        res = runner.run({"id": "tb", "state": {"phase": "fix", "repo": str(repo)}})
        self.assertTrue(res.success)
        self.assertEqual(res.steps, 3)
        self.assertIn("flow.real-fix-test", res.used_assets)
        self.assertNotIn("flow.real-patch", res.used_assets)

    def test_skip_is_recorded_in_trace(self):
        repo = make_repo(self.root / "trace", "wrong_result")
        assets = real_assets()
        runner = Runner(assets, real_toolbox(), run_dir=self.root / "trace")
        res = runner.run({"id": "trace", "state": {"phase": "fix", "repo": str(repo)}})

        from eel.trace import read_trace

        records = read_trace(res.trace_path)
        skipped = [r for r in records if r.outcome == "skipped"]
        self.assertTrue(skipped, "跳过的流必须留下 trace，否则不可观测")
        self.assertEqual(skipped[0].asset_id, "flow.real-fix-test")


class TestServeParity(unittest.TestCase):
    """训练期与推理期必须是同一套语义——这里曾经分歧过。"""

    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _manifest(self):
        return compile_agentset(
            real_assets(),
            [{"agent_id": "agent.real", "route_id": "route.real-fix",
              "task_class": "python-repo-fix"}],
            set_id="t", factory_commit="abc",
        )

    def test_serve_handles_test_bug(self):
        repo = make_repo(self.root / "s1", "test_file_bug")
        res = ServeRunner(self._manifest(), real_toolbox()).run(
            {"id": "s1", "state": {"phase": "fix", "repo": str(repo)}}
        )
        self.assertEqual(res.status, DONE, res.reason)
        self.assertEqual(res.steps, 3)

    def test_serve_handles_impl_bug(self):
        repo = make_repo(self.root / "s2", "syntax_error")
        res = ServeRunner(self._manifest(), real_toolbox()).run(
            {"id": "s2", "state": {"phase": "fix", "repo": str(repo)}}
        )
        self.assertEqual(res.status, DONE, res.reason)


if __name__ == "__main__":
    unittest.main()
