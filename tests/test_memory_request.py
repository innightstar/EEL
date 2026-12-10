import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.memory import MemoryStore  # noqa: E402
from eel.memory_request import Need, fulfil, needs_from_text  # noqa: E402


class TestRequest(unittest.TestCase):
    """agent 抛需求，工具回条目；没找到要明说，不能塞不相关的。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "mem")
        self.store.add({"kind": "entity", "key": "项目名",
                        "value": "用户的项目叫「夜航」。", "confidence": 0.95},
                       "s1")
        self.store.add({"kind": "fact", "key": "部署位置",
                        "value": "项目部署在 D 盘。", "confidence": 0.9}, "s1")
        self.store.add({"kind": "preference", "key": "语气",
                        "value": "回答要短。", "confidence": 0.8}, "s1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_relevant_need_returns_entries(self):
        bundle = fulfil({"needs": [{"about": "项目名称"}]}, self.store, "s1")
        self.assertTrue(bundle.hits)
        self.assertIn("夜航", bundle.hits[0].memory.value)

    def test_unrelated_need_reports_unmet_not_noise(self):
        """问"宠物"不能返回项目记忆——这是实测踩过的坑。"""
        bundle = fulfil({"needs": [{"about": "用户的宠物"}]}, self.store, "s1")
        self.assertEqual(bundle.hits, [])
        self.assertIn("用户的宠物", bundle.unmet)

    def test_kind_filter(self):
        bundle = fulfil({"needs": [{"about": "项目", "kinds": ["preference"]}]},
                        self.store, "s1")
        for hit in bundle.hits:
            self.assertEqual(hit.memory.kind, "preference")

    def test_confidence_filter(self):
        bundle = fulfil({"needs": [{"about": "语气", "min_confidence": 0.95}]},
                        self.store, "s1")
        self.assertEqual(bundle.hits, [])

    def test_limit_respected(self):
        bundle = fulfil({"needs": [{"about": "项目", "limit": 1}]},
                        self.store, "s1")
        self.assertLessEqual(len(bundle.hits), 1)

    def test_empty_needs_returns_nothing(self):
        bundle = fulfil({"needs": []}, self.store, "s1")
        self.assertEqual((bundle.hits, bundle.unmet), ([], []))

    def test_scope_isolation(self):
        bundle = fulfil({"needs": [{"about": "项目名"}]}, self.store, "other")
        self.assertEqual(bundle.hits, [])

    def test_render_groups_by_need_and_marks_unmet(self):
        bundle = fulfil({"needs": [{"about": "项目名称"},
                                   {"about": "宠物的名字"}]}, self.store, "s1")
        text = bundle.render()
        self.assertIn("需求「项目名称」", text)
        self.assertIn("没有找到", text)
        self.assertIn("confidence", text)

    def test_to_dict_is_json_serialisable(self):
        bundle = fulfil({"needs": [{"about": "部署"}]}, self.store, "s1")
        json.dumps(bundle.to_dict(), ensure_ascii=False)


class TestNeedParsing(unittest.TestCase):
    def test_parse_defaults(self):
        need = Need.parse({"about": "项目"})
        self.assertEqual(need.limit, 5)
        self.assertEqual(need.kinds, ())

    def test_parse_drops_unknown_kinds(self):
        need = Need.parse({"about": "项目", "kinds": ["fact", "乱写"]})
        self.assertEqual(need.kinds, ("fact",))

    def test_needs_from_text_is_rough_only(self):
        needs = needs_from_text("我的项目叫什么？部署在哪？")
        self.assertTrue(needs)
        self.assertTrue(all(isinstance(n.about, str) for n in needs))


if __name__ == "__main__":
    unittest.main()
