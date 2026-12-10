import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.persona import PersonaError, load  # noqa: E402

DRAFT = ROOT / "specs" / "eel-persona.v2-draft.json"


class TestCharacter(unittest.TestCase):
    """形象层：锚点/气质/语气/不扮演。"""

    def test_draft_loads_with_character(self):
        persona = load(DRAFT)
        self.assertIn("anchor", persona.character)
        self.assertTrue(persona.character["traits"])
        self.assertTrue(persona.sources)

    def test_prompt_block_renders_character(self):
        block = load(DRAFT).prompt_block()
        for label in ("形象锚点", "气质", "说话方式", "不扮演"):
            self.assertIn(label, block)

    def test_anchor_mentions_black_whale(self):
        persona = load(DRAFT)
        self.assertTrue(any("黑鲸" in line for line in persona.character["anchor"]))

    def test_not_playing_fan_made_persona(self):
        persona = load(DRAFT)
        joined = " ".join(persona.character["not"])
        self.assertIn("鲸鱼娘", joined)
        self.assertIn("二创", joined)

    def test_character_changes_digest(self):
        v1 = load(ROOT / "specs" / "eel-persona.json")
        v2 = load(DRAFT)
        self.assertNotEqual(v1.digest, v2.digest)

    def test_bad_character_shape_rejected(self):
        import json
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "bad.json"
            path.write_text(json.dumps({
                "version": 1, "identity": "x",
                "character": {"anchor": 42}}), encoding="utf-8")
            with self.assertRaises(PersonaError) as ctx:
                load(path)
            self.assertIn("character.anchor", str(ctx.exception))
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)

    def test_character_is_optional(self):
        """没写 character 的旧设定必须还能加载（向后兼容）。"""
        v1 = load(ROOT / "specs" / "eel-persona.json")
        self.assertEqual(dict(v1.character), {})
        self.assertNotIn("形象锚点", v1.prompt_block())


if __name__ == "__main__":
    unittest.main()
