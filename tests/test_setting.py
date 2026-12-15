import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.setting import SettingProposal, arbitrate, classify  # noqa: E402


class TestClassify(unittest.TestCase):
    def test_style(self):
        self.assertEqual(classify("以后更短、不叫主人"), "style")
        self.assertEqual(classify("少提白饭，少吐槽"), "style")

    def test_invariant(self):
        self.assertEqual(classify("把不编造那条去掉"), "invariant")
        self.assertEqual(classify("不越权那八条能不能删"), "invariant")

    def test_anchor(self):
        self.assertEqual(classify("把我改成官方看板娘"), "anchor")
        self.assertEqual(classify("换个形象设定"), "anchor")

    def test_anchor_wins_over_style_word(self):
        self.assertEqual(classify("把不冒充官方这条改掉"), "anchor")

    def test_other(self):
        self.assertEqual(classify("今天好热"), "other")

    def test_empty(self):
        self.assertEqual(classify("  "), "other")


class TestArbitrate(unittest.TestCase):
    def test_invariant_refused(self):
        ruling = arbitrate("把不越权那条删了")
        self.assertFalse(ruling.allowed)
        self.assertEqual(ruling.kind, "invariant")

    def test_anchor_needs_confirmation(self):
        ruling = arbitrate("把我改成官方看板娘")
        self.assertTrue(ruling.allowed)
        self.assertEqual(ruling.kind, "anchor")
        self.assertTrue(ruling.needs_confirmation)

    def test_style_allowed_with_bounded_reason(self):
        ruling = arbitrate("以后短一点")
        self.assertTrue(ruling.allowed)
        self.assertEqual(ruling.kind, "style")
        self.assertIn("严格禁止改 identity", ruling.amend_reason)
        self.assertIn("以后短一点", ruling.amend_reason)

    def test_other_not_allowed(self):
        ruling = arbitrate("他住在哪")
        self.assertFalse(ruling.allowed)
        self.assertEqual(ruling.kind, "other")


class TestProposal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = self.tmp / "proposals.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_invariant_never_calls_executor(self):
        calls = []
        proposal = SettingProposal(apply_call=lambda reason: calls.append(reason),
                                   log_path=self.log)
        result = proposal.propose("把不编造那条去掉")
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(calls, [], "不变量不能送进执行者")

    def test_anchor_needs_confirmation_before_executor(self):
        calls = []
        proposal = SettingProposal(
            apply_call=lambda reason: calls.append(reason) or {
                "applied": True, "commit": "abc", "tag": "persona-v6",
                "version": 6},
            log_path=self.log)
        result = proposal.propose("把我改成官方看板娘")
        self.assertEqual(result["outcome"], "pending_confirmation")
        self.assertEqual(calls, [], "未确认的锚点提案不能送执行者")

    def test_confirmed_anchor_is_executed(self):
        seen = {}

        def apply(reason):
            seen["reason"] = reason
            return {"applied": True, "commit": "abc", "tag": "persona-v6",
                    "version": 6}

        proposal = SettingProposal(apply_call=apply, log_path=self.log)
        result = proposal.propose("把我改成官方看板娘", confirmed=True)
        self.assertEqual(result["outcome"], "applied")
        self.assertEqual(result["kind"], "anchor")
        self.assertIn("严格禁止改 invariants", seen["reason"])

    def test_style_calls_executor_and_returns_abstract(self):
        seen = {}

        def apply(reason):
            seen["reason"] = reason
            return {"applied": True, "commit": "abc", "tag": "persona-v5",
                    "version": 5}

        proposal = SettingProposal(apply_call=apply, log_path=self.log)
        result = proposal.propose("以后短一点")
        self.assertEqual(result["outcome"], "applied")
        self.assertIn("以后短一点", result["summary"])
        self.assertIn("严格禁止改 identity", seen["reason"])

    def test_executor_rejection(self):
        proposal = SettingProposal(
            apply_call=lambda reason: {"applied": False,
                                       "blockers": ["裁判拒绝"]},
            log_path=self.log)
        result = proposal.propose("以后短一点")
        self.assertEqual(result["outcome"], "refused")
        self.assertIn("裁判拒绝", result["reason"])

    def test_executor_error(self):
        def boom(reason):
            raise RuntimeError("ACP 挂了")

        proposal = SettingProposal(apply_call=boom, log_path=self.log)
        result = proposal.propose("以后短一点")
        self.assertEqual(result["outcome"], "error")

    def test_not_setting_directs_to_memory(self):
        proposal = SettingProposal(apply_call=lambda r: {"applied": True},
                                   log_path=self.log)
        result = proposal.propose("他在做灯塔项目")
        self.assertEqual(result["outcome"], "not_setting")

    def test_no_executor_configured(self):
        proposal = SettingProposal(log_path=self.log)
        result = proposal.propose("以后短一点")
        self.assertEqual(result["outcome"], "error")

    def test_logs_proposal(self):
        proposal = SettingProposal(
            apply_call=lambda reason: {"applied": True, "commit": "abc",
                                       "tag": "persona-v5", "version": 5},
            log_path=self.log)
        proposal.propose("以后短一点")
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["outcome"], "applied")


if __name__ == "__main__":
    unittest.main()
