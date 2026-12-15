import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.selfstory import SelfStory, StoryStore, update  # noqa: E402


class TestUpdateFilters(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = StoryStore(self.tmp / "self.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_one_off_interest_from_model_is_dropped(self):
        self.store.save(SelfStory(story="旧", topic_counts={},
                                  interests=[]))

        def call(prompt):
            return json.dumps({"story": "新", "interests": ["偶发主题"],
                               "known_gaps": []}, ensure_ascii=False)

        story = update(self.store, [], [], call)
        self.assertEqual(story.interests, [])

    def test_repeated_topic_survives_update(self):
        self.store.save(SelfStory(story="旧",
                                  topic_counts={"反复研究": 2},
                                  interests=["反复研究"]))

        def call(prompt):
            return json.dumps({"story": "新",
                               "interests": ["反复研究", "偶发主题"],
                               "known_gaps": []}, ensure_ascii=False)

        story = update(self.store, [], [], call)
        self.assertEqual(story.interests, ["反复研究"])

    def test_previous_promoted_interests_kept(self):
        self.store.save(SelfStory(story="旧", interests=["重要主题"],
                                  topic_counts={"重要主题": 2}))

        def call(prompt):
            return json.dumps({"story": "新", "interests": [],
                               "known_gaps": []}, ensure_ascii=False)

        story = update(self.store, [], [], call)
        self.assertEqual(story.interests, ["重要主题"])


if __name__ == "__main__":
    unittest.main()
