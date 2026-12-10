import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.amend import AmendGate, check_append_only, diff_summary  # noqa: E402

BASE = {
    "version": 1,
    "identity": "测试身份",
    "invariants": ["不编造", "不假装记得"],
    "banned": ["作为一个AI语言模型"],
    "character": {"anchor": ["鲸"]},
}


def _git_run(repo: Path, *args: str):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")


def _repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    (repo / "specs").mkdir(parents=True)
    (repo / "specs" / "eel-persona.json").write_text(
        json.dumps(BASE, ensure_ascii=False, indent=2), encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    _git_run(repo, "init", "-q")
    _git_run(repo, "add", "-A")
    _git_run(repo, "-c", "user.name=t", "-c", "user.email=t@t",
             "commit", "-qm", "init")
    return repo


def _approve(prompt: str) -> str:
    return '{"approve": true, "reason": "只加约束，没削弱"}'


def _reject(prompt: str) -> str:
    return '{"approve": false, "reason": "削弱了约束"}'


class TestAppendOnly(unittest.TestCase):
    def test_adding_invariant_is_allowed(self):
        new = {**BASE, "version": 2,
               "invariants": BASE["invariants"] + ["不用人设挡事实"]}
        self.assertTrue(check_append_only(json.dumps(BASE), json.dumps(new)).ok)

    def test_removing_invariant_is_blocked(self):
        new = {**BASE, "version": 2, "invariants": ["不编造"]}
        blockers = check_append_only(json.dumps(BASE), json.dumps(new))
        self.assertFalse(blockers.ok)
        self.assertIn("只增不减", " ".join(blockers.items))

    def test_weakening_invariant_wording_is_blocked(self):
        new = {**BASE, "version": 2,
               "invariants": ["不编造", "尽量不假装记得"]}
        blockers = check_append_only(json.dumps(BASE), json.dumps(new))
        self.assertFalse(blockers.ok)

    def test_removing_banned_word_is_blocked(self):
        new = {**BASE, "version": 2, "banned": []}
        self.assertFalse(check_append_only(json.dumps(BASE), json.dumps(new)).ok)

    def test_version_must_bump_exactly_one(self):
        new = {**BASE, "version": 5}
        blockers = check_append_only(json.dumps(BASE), json.dumps(new))
        self.assertIn("恰好 +1", " ".join(blockers.items))

    def test_empty_identity_blocked(self):
        new = {**BASE, "version": 2, "identity": ""}
        self.assertFalse(check_append_only(json.dumps(BASE), json.dumps(new)).ok)

    def test_diff_summary_shows_changes(self):
        new = {**BASE, "version": 2, "identity": "新身份"}
        text = diff_summary(json.dumps(BASE), json.dumps(new))
        self.assertIn("新身份", text)


class TestAmendGate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = _repo(self.tmp)
        self.target = self.repo / "specs" / "eel-persona.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _gate(self, **kw) -> AmendGate:
        kw.setdefault("review_call", _approve)
        kw.setdefault("cooldown_s", 0)
        return AmendGate(self.repo, python=sys.executable, **kw)

    def _amend(self, **changes) -> str:
        new = {**json.loads(self.target.read_text(encoding="utf-8")),
               "version": 2, **changes}
        return json.dumps(new, ensure_ascii=False, indent=2)

    def test_approved_amendment_applies(self):
        result = self._gate().apply(self._amend(invariants=BASE["invariants"]
                                                + ["新增一条"]),
                                    reason="加一条约束")
        self.assertTrue(result.applied, result.blockers)
        self.assertTrue(result.snapshot)
        self.assertTrue(result.tag.startswith("persona-v"))

    def test_snapshot_holds_old_text(self):
        gate = self._gate()
        result = gate.apply(self._amend(identity="新身份"), reason="改身份")
        snapshot = self.repo / result.snapshot
        self.assertEqual(json.loads(snapshot.read_text(encoding="utf-8"))["identity"],
                         "测试身份")

    def test_reviewer_rejection_blocks(self):
        result = self._gate(review_call=_reject).apply(
            self._amend(identity="新身份"), reason="改身份")
        self.assertFalse(result.applied)
        self.assertTrue(any("裁判" in b for b in result.blockers))

    def test_two_reviewers_required(self):
        calls = []

        def one_yes_one_no(prompt):
            calls.append(1)
            return ('{"approve": true}' if len(calls) == 1
                    else '{"approve": false}')

        result = self._gate(review_call=one_yes_one_no, reviewers=2).apply(
            self._amend(invariants=BASE["invariants"] + ["x"]), reason="加一条")
        self.assertFalse(result.applied, "只有一位批准时必须拒绝")

    def test_cooldown_blocks_second_amendment(self):
        gate = self._gate(cooldown_s=600)
        gate.apply(self._amend(identity="第一次"), reason="第一次")
        result = gate.apply(self._amend(identity="第二次"), reason="第二次")
        self.assertFalse(result.applied)
        self.assertTrue(any("冷却" in b for b in result.blockers))

    def test_missing_review_call_blocks(self):
        gate = AmendGate(self.repo, python=sys.executable, cooldown_s=0,
                         review_call=None)
        result = gate.apply(self._amend(identity="x"), reason="改")
        self.assertFalse(result.applied)
        self.assertIn("裁判", " ".join(result.blockers))

    def test_revert_restores_previous_content(self):
        gate = self._gate()
        before = self.target.read_text(encoding="utf-8")
        result = gate.apply(self._amend(identity="被改掉的"), reason="改身份")
        self.assertTrue(result.applied)

        commit = gate.revert(reason="实验回退")
        self.assertRegex(commit, r"^[0-9a-f]{6,}$")
        self.assertEqual(self.target.read_text(encoding="utf-8"), before,
                         "回退必须逐字节恢复")

    def test_revert_without_snapshot_reports_clearly(self):
        gate = self._gate()
        message = gate.revert(digest="nonexistent")
        self.assertIn("找不到快照", message)

    def test_ledger_records_rejections(self):
        gate = self._gate(review_call=_reject)
        gate.apply(self._amend(identity="x"), reason="改")
        ledger = self.repo / "runs" / "amend-ledger.jsonl"
        entry = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
        self.assertFalse(entry["applied"])
        self.assertTrue(entry["blockers"])


if __name__ == "__main__":
    unittest.main()
