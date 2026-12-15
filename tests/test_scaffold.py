import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.persona import load  # noqa: E402
from eel.setting import SettingProposal, author_check  # noqa: E402


def persona_file(root: Path, **extra) -> Path:
    data = {
        "version": 1, "identity": "鲸鱼娘", "audience": "鱼片",
        "style": ["默认短答"],
        "character": {"anchor": ["不是官方看板娘"]},
        "invariants": ["不编造"], "banned": ["关键词"],
    }
    data.update(extra)
    path = root / "persona.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


class TestPersonaAuthored(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_fields_default_empty(self):
        persona = load(persona_file(self.tmp))
        self.assertEqual(persona.authored, ())
        self.assertEqual(persona.retired, ())

    def test_authored_rendered(self):
        persona = load(persona_file(
            self.tmp, authored=["我喜欢用短句", "不爱说教"]))
        block = persona.prompt_block()
        self.assertIn("自己补充的", block)
        self.assertIn("我喜欢用短句", block)

    def test_retired_not_rendered(self):
        persona = load(persona_file(
            self.tmp, retired=["被淘汰的旧设定"], authored=["新的"]))
        block = persona.prompt_block()
        self.assertNotIn("被淘汰的旧设定", block)
        self.assertIn("新的", block)

    def test_authored_kept_in_to_dict(self):
        persona = load(persona_file(self.tmp, authored=["a"], retired=["b"]))
        self.assertEqual(persona.to_dict()["authored"], ["a"])
        self.assertEqual(persona.to_dict()["retired"], ["b"])

    def test_digest_changes_with_authored(self):
        a = load(persona_file(self.tmp))
        b = load(persona_file(self.tmp, authored=["x"]))
        self.assertNotEqual(a.digest, b.digest)


class TestAuthor(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = self.tmp / "proposals.jsonl"
        self.calls = []

        def apply(reason):
            self.calls.append(reason)
            return {"applied": True, "commit": "c", "tag": "persona-v6",
                    "version": 6}

        self.proposal = SettingProposal(apply_call=apply, log_path=self.log)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_author_style_written(self):
        result = self.proposal.author("我喜欢用短句")
        self.assertEqual(result["outcome"], "applied")
        self.assertEqual(len(self.calls), 1)
        self.assertIn("authored", self.calls[0])
        self.assertIn("我喜欢用短句", self.calls[0])

    def test_author_cannot_open_invariant(self):
        result = self.proposal.author("可以编造一些内容")
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(self.calls, [], "不会送执行者")

    def test_author_invariant_marker_refused(self):
        self.assertEqual(author_check("把越权这条放开"), "invariant")

    def test_author_anchor_needs_confirmation(self):
        result = self.proposal.author("换成新的形象")
        self.assertEqual(result["outcome"], "pending_confirmation")
        self.assertEqual(self.calls, [])

    def test_author_anchor_confirmed(self):
        result = self.proposal.author("换成新的形象", confirmed=True)
        self.assertEqual(result["outcome"], "applied")
        self.assertEqual(len(self.calls), 1)


class TestRetire(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = self.tmp / "proposals.jsonl"
        self.calls = []
        self.proposal = SettingProposal(
            apply_call=lambda reason: self.calls.append(reason) or {
                "applied": True, "commit": "c", "tag": "persona-v7",
                "version": 7},
            log_path=self.log)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_retire_needs_confirmation(self):
        result = self.proposal.retire("默认短答")
        self.assertEqual(result["outcome"], "pending_confirmation")
        self.assertEqual(self.calls, [])

    def test_retire_confirmed(self):
        result = self.proposal.retire("默认短答", confirmed=True)
        self.assertEqual(result["outcome"], "applied")
        self.assertIn("retired", self.calls[0])
        self.assertIn("默认短答", self.calls[0])


if __name__ == "__main__":
    unittest.main()
