import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.explore import (  # noqa: E402
    classify_gap,
    pick_topics,
    prompt_for,
)


class TestClassifyGap(unittest.TestCase):
    def test_memory(self):
        self.assertEqual(classify_gap("我之前说过希望你回话多长？"), "memory")
        self.assertEqual(classify_gap("复查失败：fact/x 的内容是什么"), "memory")

    def test_local(self):
        self.assertEqual(classify_gap("星布谷地装没装在这台机器上、装在哪"),
                         "local")
        self.assertEqual(classify_gap("夜航的仓库结构和 D 盘具体目录"), "local")

    def test_web(self):
        self.assertEqual(classify_gap("sqlite-vec 是什么"), "web")
        self.assertEqual(classify_gap("Redis Sentinel quorum 和 majority 的区别"),
                         "web")

    def test_empty(self):
        self.assertEqual(classify_gap(""), "web")


class TestRoutes(unittest.TestCase):
    def test_pick_topics_sets_route(self):
        topics = pick_topics(["sqlite-vec 是什么", "我之前说过什么"], [], limit=5)
        routes = {topic.text: topic.route for topic in topics}
        self.assertEqual(routes["sqlite-vec 是什么"], "web")
        self.assertEqual(routes["我之前说过什么"], "memory")

    def test_local_prompt_forbids_web(self):
        prompt = prompt_for("local")
        self.assertIn("不要上网", prompt)
        self.assertIn("这台机器", prompt)

    def test_web_prompt_allows_web(self):
        prompt = prompt_for("web")
        self.assertIn("web_search", prompt)

    def test_default_route_in_to_dict(self):
        topic = pick_topics(["sqlite-vec 是什么"], [], limit=1)[0]
        self.assertEqual(topic.to_dict()["route"], "web")


if __name__ == "__main__":
    unittest.main()
