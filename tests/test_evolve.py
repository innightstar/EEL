import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.evolve import Evolver, summarise  # noqa: E402

def _git_run(repo: Path, *args: str):
    """夹具里的 git 调用必须显式 UTF-8：控制台是 GBK，否则解码就崩。"""
    return subprocess.run(["git", *args], cwd=repo, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")


def _make_repo(tmp: Path) -> Path:
    """造一个最小 git 仓库：有 tests/、有禁区文件。"""
    repo = tmp / "repo"
    (repo / "eel").mkdir(parents=True)
    (repo / "specs").mkdir()
    (repo / "tests").mkdir()

    (repo / "eel" / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "eel" / "persona.py").write_text("VERSION = 1\n", encoding="utf-8")
    (repo / "specs" / "eel-persona.json").write_text("{}\n", encoding="utf-8")
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "tests" / "test_core.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n"
        "    def test_ok(self):\n        self.assertTrue(True)\n",
        encoding="utf-8")
    _git_run(repo, "init", "-q")
    _git_run(repo, "add", "-A")
    _git_run(repo, "-c", "user.name=t", "-c", "user.email=t@t",
             "commit", "-qm", "init")
    return repo


class TestEvolver(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = _make_repo(self.tmp)
        self.evolver = Evolver(self.repo, python=sys.executable)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _stage_with(self, rel: str, text: str):
        proposal = self.evolver.begin("测试目标")
        target = proposal.stage / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return proposal

    def test_stage_is_a_copy_not_the_repo(self):
        proposal = self.evolver.begin("改点东西")
        self.assertTrue((proposal.stage / "eel" / "core.py").exists())
        self.assertNotEqual(proposal.stage.resolve(), self.repo.resolve())

    def test_allowed_change_passes_review(self):
        proposal = self._stage_with("eel/core.py", "VALUE = 2\n")
        self.evolver.review(proposal)
        self.assertTrue(proposal.allowed, proposal.reason)
        self.assertIn("eel/core.py", proposal.changed)

    def test_forbidden_persona_is_rejected(self):
        proposal = self._stage_with("specs/eel-persona.json", '{"x":1}\n')
        self.evolver.review(proposal)
        self.assertFalse(proposal.allowed)
        self.assertIn("禁区", proposal.reason)

    def test_forbidden_evolve_gate_is_rejected(self):
        proposal = self._stage_with("eel/evolve.py", "# hacked\n")
        self.evolver.review(proposal)
        self.assertFalse(proposal.allowed)

    def test_out_of_scope_path_is_rejected(self):
        proposal = self._stage_with("web/app.js", "1\n")
        self.evolver.review(proposal)
        self.assertFalse(proposal.allowed)
        self.assertIn("超出允许范围", proposal.reason)

    def test_no_change_is_rejected(self):
        proposal = self.evolver.begin("什么都不改")
        self.evolver.review(proposal)
        self.assertFalse(proposal.allowed)
        self.assertIn("没有任何改动", proposal.reason)

    def test_failing_tests_block_landing(self):
        proposal = self._stage_with(
            "tests/test_broken.py",
            "import unittest\n\nclass T(unittest.TestCase):\n"
            "    def test_bad(self):\n        self.fail('boom')\n")
        self.evolver.review(proposal)
        self.evolver.validate(proposal)
        self.assertFalse(proposal.tests_ok)
        self.evolver.land(proposal)
        self.assertFalse(proposal.landed)
        # 活仓库没被动过
        self.assertEqual(
            (self.repo / "eel" / "core.py").read_text(encoding="utf-8"),
            "VALUE = 1\n")

    def test_green_change_lands_and_commits(self):
        proposal = self._stage_with("eel/core.py", "VALUE = 42\n")
        self.evolver.review(proposal)
        self.evolver.validate(proposal)
        self.assertTrue(proposal.tests_ok, proposal.test_output[-300:])
        self.evolver.land(proposal)
        self.assertTrue(proposal.landed)
        self.assertEqual(
            (self.repo / "eel" / "core.py").read_text(encoding="utf-8"),
            "VALUE = 42\n")
        log = _git_run(self.repo, "log", "--oneline", "-1").stdout
        self.assertIn("evolve:", log)

    def test_ledger_records_every_attempt(self):
        proposal = self._stage_with("specs/eel-persona.json", "{}\n")
        self.evolver.review(proposal)
        self.evolver.land(proposal)
        ledger = self.evolver.root / "ledger.jsonl"
        self.assertTrue(ledger.exists())
        entry = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
        self.assertFalse(entry["landed"])
        self.assertIn("未落地", entry["note"])

    def test_summary_is_one_line(self):
        proposal = self._stage_with("eel/core.py", "VALUE = 3\n")
        self.evolver.review(proposal)
        self.evolver.validate(proposal)
        self.evolver.land(proposal)
        text = summarise(proposal)
        self.assertIn("已落地", text)
        self.assertNotIn("\n\n\n", text)


if __name__ == "__main__":
    unittest.main()
