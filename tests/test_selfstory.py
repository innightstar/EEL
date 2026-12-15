import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.selfstory import (  # noqa: E402
    SelfStory,
    StoryStore,
    build_material,
    parse,
    update,
)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = StoryStore(self.tmp / "self.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestStore(Base):
    def test_empty_when_missing(self):
        self.assertEqual(self.store.load().story, "")

    def test_save_increments_version(self):
        story = SelfStory(story="第一版")
        self.assertEqual(self.store.save(story).version, 1)
        self.assertEqual(self.store.save(SelfStory(story="第二版")).version, 2)

    def test_round_trip(self):
        self.store.save(SelfStory(story="我是谁", interests=["记忆"],
                                  known_gaps=["没读过源码"]))
        loaded = self.store.load()
        self.assertEqual(loaded.story, "我是谁")
        self.assertEqual(loaded.interests, ["记忆"])

    def test_history_appended(self):
        self.store.save(SelfStory(story="一"))
        self.store.save(SelfStory(story="二"))
        lines = self.store.history.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)

    def test_corrupt_file_returns_empty(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("{坏", encoding="utf-8")
        self.assertEqual(self.store.load().story, "")


class TestRender(Base):
    def test_empty_story_renders_empty(self):
        self.assertEqual(SelfStory().render(), "")

    def test_includes_interests_and_gaps(self):
        story = SelfStory(version=3, story="我是 EEL 的对话端",
                          interests=["可回退的设计"], known_gaps=["没读过源码"])
        text = story.render()
        self.assertIn("关于你自己", text)
        self.assertNotIn("自画像 v", text)
        self.assertIn("可回退", text)
        self.assertIn("没读过源码", text)

    def test_truncates_long_story(self):
        story = SelfStory(story="很长" * 500)
        self.assertLessEqual(len(story.render(max_chars=100)), 400)


class TestParse(unittest.TestCase):
    def test_good_json(self):
        data = parse(json.dumps({"story": "我是", "interests": ["a"],
                                 "opinions": [{"about": "x", "stance": "y",
                                               "why": "z"}],
                                 "known_gaps": ["g"]}))
        self.assertEqual(data["story"], "我是")
        self.assertEqual(data["opinions"][0]["about"], "x")

    def test_garbage_returns_empty(self):
        self.assertEqual(parse("我觉得我挺好的"), {})

    def test_limits_counts(self):
        data = parse(json.dumps({"story": "s",
                                 "interests": [str(i) for i in range(10)]}))
        self.assertLessEqual(len(data["interests"]), 4)


class TestUpdate(Base):
    def test_writes_from_model_output(self):
        def call(prompt):
            self.assertIn("自画像", prompt)
            return json.dumps({"story": "我最近在调哨兵",
                               "interests": ["哨兵"],
                               "known_gaps": ["没读过源码"]},
                              ensure_ascii=False)

        story = update(self.store, [{"kind": "fact", "key": "k",
                                     "value": "v", "scope": "s1"}], [],
                       call)
        self.assertEqual(story.version, 1)
        self.assertIn("哨兵", story.story)
        self.assertEqual(story.sources, ["s1"])

    def test_bad_output_keeps_previous(self):
        self.store.save(SelfStory(story="旧的自画像"))

        def call(prompt):
            return "我不太想写"

        story = update(self.store, [], [], call)
        self.assertEqual(story.story, "旧的自画像")
        self.assertEqual(self.store.load().version, 1)

    def test_model_error_keeps_previous(self):
        self.store.save(SelfStory(story="旧的"))

        def boom(prompt):
            raise RuntimeError("模型挂了")

        self.assertEqual(update(self.store, [], [], boom).story, "旧的")


class TestMaterial(unittest.TestCase):
    def test_includes_memory_and_lore(self):
        text = build_material(
            [{"kind": "fact", "key": "哨兵", "value": "quorum 决定下线"}],
            [{"name": "夜航", "cognition": "Rust 项目"}])
        self.assertIn("quorum", text)
        self.assertIn("Rust 项目", text)

    def test_empty_material(self):
        self.assertIn("几乎没有", build_material([], []))


if __name__ == "__main__":
    unittest.main()
