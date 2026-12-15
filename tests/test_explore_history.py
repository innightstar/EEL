import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.explore import load_history, pick_topics, save_history  # noqa: E402


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "history.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_and_load(self):
        save_history("sqlite-vec 是什么", self.path)
        self.assertIn("sqlite-vec 是什么", load_history(self.path))

    def test_missing_file(self):
        self.assertEqual(load_history(self.tmp / "nope.jsonl"), set())

    def test_pick_topics_skips_excluded(self):
        topics = pick_topics(["你是fw吧", "夜航的仓库结构"],
                             [], limit=2, exclude={"你是fw吧"})
        self.assertEqual([t.text for t in topics], ["夜航的仓库结构"])

    def test_exclude_can_be_list(self):
        topics = pick_topics(["夜航的仓库结构"], [], exclude=["夜航的仓库结构"])
        self.assertEqual(topics, [])

    def test_old_history_is_ignored(self):
        self.path.write_text(
            '{"at": "2020-01-01T00:00:00", "topic": "旧主题"}\n',
            encoding="utf-8")
        self.assertEqual(load_history(self.path), set())


class TestNormDedupe(unittest.TestCase):
    def test_prefix_variants_dedupe(self):
        from eel.explore import _norm_topic

        left = _norm_topic("天火魔龙 菲尔摩杰格：用户提到某设定")
        right = _norm_topic("topic/天火魔龙菲尔摩杰格：用户提到某设定")
        self.assertEqual(left, right)

    def test_history_excludes_other_prefix(self):
        topics = pick_topics(
            ["topic/天火魔龙菲尔摩杰格：用户提到某设定"],
            [], exclude={"天火魔龙 菲尔摩杰格：用户提到某设定"})
        self.assertEqual(topics, [])


if __name__ == "__main__":
    unittest.main()
