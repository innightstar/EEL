import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.persona import PersonaError, load  # noqa: E402

LIVE = ROOT / "specs" / "eel-persona.json"


def _minimal(tmp: Path, **extra) -> Path:
    payload = {"version": 1, "identity": "测试用", "invariants": ["不编造"]}
    payload.update(extra)
    path = tmp / "p.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class TestCharacter(unittest.TestCase):
    """形象层：锚点/气质/语气/边界。当前生效的是鲸鱼娘人设。"""

    def test_live_persona_has_character(self):
        persona = load(LIVE)
        self.assertIn("anchor", persona.character)
        self.assertTrue(persona.character["traits"])
        self.assertTrue(persona.sources)

    def test_prompt_block_renders_character(self):
        block = load(LIVE).prompt_block()
        for label in ("形象锚点", "气质", "说话方式", "不扮演"):
            self.assertIn(label, block)

    def test_character_is_fan_made_and_says_so(self):
        """用人设可以，但必须承认是民间二创、不是官方看板娘。"""
        persona = load(LIVE)
        joined = " ".join(persona.character.get("anchor", ()))
        self.assertIn("二创", joined)
        self.assertIn("不是官方看板娘", joined)

    def test_invariants_survive_persona_switch(self):
        """换人设不能把不变量换掉——这是 L0 的底线。"""
        persona = load(LIVE)
        text = " ".join(persona.invariants)
        for key in ("不编造", "不假装记得", "不冒充执行", "不泄露内部", "不越权"):
            self.assertIn(key, text)

    def test_persona_cannot_be_used_to_dodge_facts(self):
        persona = load(LIVE)
        self.assertIn("不用人设挡事实", " ".join(persona.invariants))

    def test_bad_character_shape_rejected(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = _minimal(tmp, character={"anchor": 42})
            with self.assertRaises(PersonaError) as ctx:
                load(path)
            self.assertIn("character.anchor", str(ctx.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_character_is_optional(self):
        """没写 character 的设定必须还能加载（向后兼容）。"""
        tmp = Path(tempfile.mkdtemp())
        try:
            persona = load(_minimal(tmp))
            self.assertEqual(dict(persona.character), {})
            self.assertNotIn("形象锚点", persona.prompt_block())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_character_changes_digest(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            plain = load(_minimal(tmp))
            with_char = load(_minimal(tmp, character={"anchor": ["鲸"]}))
            self.assertNotEqual(plain.digest, with_char.digest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
