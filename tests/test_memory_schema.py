import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.memory import MemoryStore  # noqa: E402
from eel.memory_consolidate import apply_plan, build_plan  # noqa: E402
from eel.memory_schema import (  # noqa: E402
    SCHEMA_VERSION,
    canonical_key,
    is_fuzzy,
    normalise,
    parse_key,
    valid_key,
)


class TestKeyGrammar(unittest.TestCase):
    def test_parse_person(self):
        parts = parse_key("person/2651208410/称呼")
        self.assertEqual((parts.type, parts.subject, parts.attribute),
                         ("person", "2651208410", "称呼"))

    def test_parse_rejects_legacy(self):
        self.assertIsNone(parse_key("成员 汤尚 称呼"))

    def test_valid_key(self):
        self.assertTrue(valid_key("topic/原神"))

    def test_invalid_type(self):
        self.assertFalse(valid_key("misc/原神"))

    def test_build_roundtrip(self):
        self.assertEqual(parse_key("fact/夜航/部署").key(), "fact/夜航/部署")


class TestCanonical(unittest.TestCase):
    def test_person_with_qq(self):
        key, _ = canonical_key({"kind": "entity", "key": "成员 汤尚 称呼",
                                "value": "群昵称为「风水神鱼」，QQ 1243651253"})
        self.assertEqual(key, "person/1243651253/称呼")

    def test_person_without_qq_is_topic(self):
        key, _ = canonical_key({"kind": "entity", "key": "作品 一拳超人",
                                "value": "动画作品《一拳超人》"})
        self.assertTrue(key.startswith("topic/"))

    def test_preference_maps_to_pref(self):
        key, _ = canonical_key({"kind": "preference", "key": "回答风格",
                                "value": "不要垫场语"})
        self.assertTrue(key.startswith("pref/"))

    def test_legacy_prefix_not_duplicated(self):
        key, _ = canonical_key({"kind": "fact", "key": "fact/夜航/Rust",
                                "value": "夜航用 Rust"})
        self.assertEqual(key.count("fact/"), 1)

    def test_fuzzy_detected(self):
        self.assertTrue(is_fuzzy({"kind": "entity", "key": "x",
                                  "value": "用户提到的一个程序，尚无法确认"}))

    def test_normalise_sets_schema(self):
        record = normalise({"kind": "fact", "key": "夜航", "value": "夜航用 Rust",
                            "confidence": 0.9})
        self.assertEqual(record["schema"], SCHEMA_VERSION)


class TestConsolidate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "mem")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_merges_same_fact_different_wording(self):
        self.store.add({"kind": "fact", "key": "夜航技术栈：Rust",
                        "value": "「夜航」项目使用 Rust 语言。"}, "s1")
        self.store.add({"kind": "fact", "key": "夜航使用Rust语言",
                        "value": "「夜航」项目是用 Rust 语言写的。"}, "s1",
                       force=True)
        plan = build_plan(self.store, "s1")
        self.assertTrue(plan.merges, "同义记录应该被合并")
        apply_plan(self.store, "s1", plan)
        active = self.store.active("s1")
        self.assertEqual(len(active), 1)
        self.assertTrue(active[0].key.startswith("fact/"))

    def test_keeps_distinct_facts(self):
        self.store.add({"kind": "fact", "key": "部署", "value": "夜航部署在 D 盘。"},
                       "s1")
        self.store.add({"kind": "fact", "key": "语言", "value": "夜航用 Rust 写。"},
                       "s1")
        apply_plan(self.store, "s1", build_plan(self.store, "s1"))
        self.assertEqual(len(self.store.active("s1")), 2)

    def test_no_cross_scope_merge(self):
        self.store.add({"kind": "fact", "key": "项目", "value": "夜航用 Rust"},
                       "a")
        self.store.add({"kind": "fact", "key": "项目", "value": "夜航用 Rust"},
                       "b")
        for scope in ("a", "b"):
            apply_plan(self.store, scope, build_plan(self.store, scope))
        self.assertEqual(len(self.store.active("a")), 1)
        self.assertEqual(len(self.store.active("b")), 1)

    def test_history_is_kept_not_deleted(self):
        self.store.add({"kind": "fact", "key": "夜航技术栈：Rust",
                        "value": "「夜航」项目使用 Rust 语言。"}, "s1")
        self.store.add({"kind": "fact", "key": "夜航使用Rust语言",
                        "value": "「夜航」项目是用 Rust 语言写的。"}, "s1",
                       force=True)
        apply_plan(self.store, "s1", build_plan(self.store, "s1"))
        self.assertGreater(len(self.store.all("s1")), 1,
                           "旧记录必须留在文件里（只标记不删除）")

    def test_apply_is_idempotent(self):
        self.store.add({"kind": "fact", "key": "夜航",
                        "value": "夜航用 Rust 写"}, "s1")
        apply_plan(self.store, "s1", build_plan(self.store, "s1"))
        first = len(self.store.active("s1"))
        apply_plan(self.store, "s1", build_plan(self.store, "s1"))
        self.assertEqual(len(self.store.active("s1")), first)

    def test_person_aliases_not_absorbing_topics(self):
        """提到某人名字的话题不能被并进他的档案（实测踩过的过度合并）。"""
        self.store.add({"kind": "entity", "key": "成员 天火魔龙 称呼",
                        "value": "昵称「天火魔龙」，QQ 2651208410"}, "s1")
        self.store.add({"kind": "entity", "key": "话题 三国杀",
                        "value": "天火魔龙常玩三国杀"}, "s1")
        plan = build_plan(self.store, "s1")
        keys = {g.key for g in plan.groups}
        self.assertIn("person/2651208410/称呼", keys)
        self.assertTrue(any(k.startswith("topic/") for k in keys),
                        "三国杀应留在 topic，不该被并成人物")


if __name__ == "__main__":
    unittest.main()
