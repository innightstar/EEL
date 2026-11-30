import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.entry import (  # noqa: E402
    EXPLORE,
    explore_allowed,
    ROLE_ADVERSARY,
    ROLE_PROPOSER,
    SERVING,
    TRAINING,
    Entry,
    adversarial_check,
    classify,
    gate_on_finding,
)


def _ok(*a, **k):
    return {"status": "done"}


class TestClassify(unittest.TestCase):
    def test_frozen_and_ready_serves(self):
        s = classify("t", frozen_ready=True, has_journal=False)
        self.assertEqual(s.phase, SERVING)

    def test_frozen_but_not_ready_trains(self):
        s = classify("t", frozen_ready=False, has_journal=False)
        self.assertEqual(s.phase, TRAINING)
        self.assertIn("readiness", s.reason)

    def test_unfinished_journal_resumes_from_next_round(self):
        s = classify("t", frozen_ready=None, has_journal=True, journal_rounds=3)
        self.assertEqual(s.phase, TRAINING)
        self.assertEqual(s.resume_round, 4)

    def test_finished_journal_is_not_training(self):
        """日志显示已收敛，就不该再"续训"——否则会反复训同一个类。"""
        s = classify("t", frozen_ready=None, has_journal=True, journal_rounds=5,
                     journal_finished=True)
        self.assertEqual(s.phase, EXPLORE)

    def test_converged_but_not_frozen_is_training(self):
        """收敛 ≠ 可执行：还差冻结这一步。"""
        s = classify("t", frozen_ready=None, has_journal=True, journal_rounds=7,
                     journal_finished=True, has_assets=True, converged=True)
        self.assertEqual(s.phase, TRAINING)
        self.assertIn("冻结", s.reason)

    def test_assets_without_evidence_trains(self):
        s = classify("t", frozen_ready=None, has_journal=False, has_assets=True)
        self.assertEqual(s.phase, TRAINING)

    def test_nothing_at_all_explores(self):
        s = classify("t", frozen_ready=None, has_journal=False)
        self.assertEqual(s.phase, EXPLORE)

    def test_serving_wins_over_training_evidence(self):
        """能执行就执行：已收敛的类不该被旧日志拖回训练。"""
        s = classify("t", frozen_ready=True, has_journal=True, journal_rounds=2)
        self.assertEqual(s.phase, SERVING)


class TestEntryRouting(unittest.TestCase):
    def _entry(self):
        calls = {"serve": 0, "train": 0, "explore": 0}

        def serve(tc, payload):
            calls["serve"] += 1
            return {"status": "done"}

        def train(tc, payload, resume):
            calls["train"] += 1
            return {"status": "done", "resume": resume}

        def explore(tc, payload):
            calls["explore"] += 1
            return {"status": "refused"}

        return Entry(serve=serve, train=train, explore=explore), calls

    def test_serving_goes_to_serve(self):
        entry, calls = self._entry()
        out = entry.run("t", classify("t", frozen_ready=True, has_journal=False))
        self.assertEqual(calls, {"serve": 1, "train": 0, "explore": 0})
        self.assertEqual(out.phase, SERVING)
        self.assertEqual(out.status, "done")

    def test_training_gets_resume_round(self):
        entry, calls = self._entry()
        state = classify("t", frozen_ready=None, has_journal=True, journal_rounds=6)
        out = entry.run("t", state)
        self.assertEqual(calls["train"], 1)
        self.assertEqual(out.detail["resume"], 7)

    def test_explore_can_refuse_without_spec(self):
        entry, calls = self._entry()
        out = entry.run("t", classify("t", frozen_ready=None, has_journal=False))
        self.assertEqual(calls["explore"], 1)
        self.assertEqual(out.status, "refused")


class _Sub:
    def __init__(self, payload):
        self.payload = payload
        self.name = "stub"

    def run(self, role, payload):
        return self.payload


class TestExploreGuard(unittest.TestCase):
    """探索不得覆盖已有资产——这条是事故换来的。"""

    def test_allowed_when_empty(self):
        ok, why = explore_allowed(has_assets=False)
        self.assertTrue(ok)
        self.assertEqual(why, "")

    def test_blocked_when_assets_exist(self):
        ok, why = explore_allowed(has_assets=True)
        self.assertFalse(ok)
        self.assertIn("覆盖", why)


class TestAdversary(unittest.TestCase):
    def test_finding_with_counterexample(self):
        sub = _Sub({"breaks": True, "severity": "warn",
                    "counterexample": "合并校验后脏数据漏过"})
        f = adversarial_check(sub, {"assets": ["flow.data_validate"]})
        self.assertTrue(f.breaks)
        self.assertIn("脏数据", f.counterexample)
        self.assertIn("反例", f.describe())

    def test_no_finding(self):
        f = adversarial_check(_Sub({}), {})
        self.assertFalse(f.breaks)
        self.assertEqual(f.describe(), "未找到反例")

    def test_default_gate_does_not_block(self):
        """反例是线索不是判决：默认只提示，不改写状态。"""
        f = adversarial_check(_Sub({"breaks": True, "severity": "block",
                                    "counterexample": "x"}), {})
        ok, note = gate_on_finding(f, strict=False)
        self.assertTrue(ok)
        self.assertIn("提示", note)

    def test_strict_gate_blocks_blocking_finding(self):
        f = adversarial_check(_Sub({"breaks": True, "severity": "block",
                                    "counterexample": "x"}), {})
        ok, note = gate_on_finding(f, strict=True)
        self.assertFalse(ok)
        self.assertIn("阻断", note)

    def test_strict_gate_still_allows_warning(self):
        f = adversarial_check(_Sub({"breaks": True, "severity": "warn",
                                    "counterexample": "x"}), {})
        ok, _ = gate_on_finding(f, strict=True)
        self.assertTrue(ok)


class TestRolesAreAuthorized(unittest.TestCase):
    """入口是控制流的主人：角色只能做被授权的事。"""

    def test_only_two_roles_exist(self):
        import eel.entry as m

        self.assertEqual({ROLE_PROPOSER, ROLE_ADVERSARY},
                         {"proposer", "adversary"})
        self.assertFalse(hasattr(m, "ROLE_JUDGE"),
                         "不该有'裁判'角色——裁决必须留在确定性代码里")

    def test_entry_does_not_call_models_directly(self):
        text = (ROOT / "eel" / "entry.py").read_text(encoding="utf-8")
        for word in ("urllib", "requests", "deepseek", "websocket"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
