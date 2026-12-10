import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.persona import (  # noqa: E402
    PersonaError,
    load,
    update,
)

SPEC = ROOT / "specs" / "eel-persona.json"


class TestLoad(unittest.TestCase):
    def test_repo_spec_loads(self):
        persona = load(SPEC)
        self.assertGreaterEqual(persona.version, 1)
        self.assertTrue(persona.identity)
        self.assertGreaterEqual(len(persona.invariants), 3)
        self.assertEqual(len(persona.digest), 16)

    def test_prompt_block_contains_invariants(self):
        persona = load(SPEC)
        block = persona.prompt_block()
        self.assertIn("不可协商", block)
        for rule in persona.invariants[:2]:
            self.assertIn(rule[:12], block)

    def test_digest_is_stable_across_loads(self):
        self.assertEqual(load(SPEC).digest, load(SPEC).digest)

    def test_missing_identity_is_rejected(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "p.json"
            path.write_text(json.dumps({"version": 1}), encoding="utf-8")
            with self.assertRaises(PersonaError) as ctx:
                load(path)
            self.assertIn("identity", str(ctx.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_bad_version_rejected(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "p.json"
            path.write_text(json.dumps({"version": 0, "identity": "x"}),
                            encoding="utf-8")
            with self.assertRaises(PersonaError):
                load(path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestAudit(unittest.TestCase):
    def test_normal_reply_passes(self):
        persona = load(SPEC)
        self.assertEqual(persona.audit("我查了一下，结论是 A。"), [])

    def test_banned_phrase_caught(self):
        persona = load(SPEC)
        problems = persona.audit("作为一个AI语言模型，我不能…")
        self.assertTrue(problems)
        self.assertIn("禁用词", problems[0])

    def test_empty_reply_caught(self):
        persona = load(SPEC)
        self.assertTrue(load(SPEC).audit("   "))


class TestImmutability(unittest.TestCase):
    """执行层不能改设定；监管层改必须升版本 + 留痕。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "p.json"
        self.path.write_text(json.dumps({
            "version": 1, "identity": "旧身份",
            "invariants": ["不编造"], "banned": [], "style": [],
            "audience": ""}, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_executor_cannot_update(self):
        with self.assertRaises(PermissionError) as ctx:
            update(self.path, changes={"identity": "新身份"}, reason="想改")
        self.assertIn("监管层", str(ctx.exception))
        self.assertEqual(load(self.path).identity, "旧身份")

    def test_supervisor_update_bumps_version_and_logs(self):
        before = load(self.path)
        after = update(self.path, changes={"identity": "新身份"},
                       reason="角色设定升级", supervisor=True)
        self.assertEqual(after.version, before.version + 1)
        self.assertNotEqual(after.digest, before.digest)
        history = self.path.with_name("p.history.jsonl")
        self.assertTrue(history.exists())
        entry = json.loads(history.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(entry["reason"], "角色设定升级")
        self.assertEqual(entry["to_version"], after.version)

    def test_update_requires_reason(self):
        with self.assertRaises(PersonaError):
            update(self.path, changes={"identity": "x"}, reason="  ",
                   supervisor=True)

    def test_persona_is_frozen_at_runtime(self):
        persona = load(self.path)
        with self.assertRaises(Exception):
            persona.identity = "改我"  # frozen dataclass


class TestPromptPriority(unittest.TestCase):
    def test_block_states_priority_over_history(self):
        block = load(SPEC).prompt_block()
        self.assertIn("优先于", block)


if __name__ == "__main__":
    unittest.main()
