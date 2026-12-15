import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.memory import (  # noqa: E402
    KINDS,
    MemoryStore,
    describe_for_agent,
    make,
    validate,
)
from eel.memory_rules import (  # noqa: E402
    MemoryDebt,
    extract,
    force_extract,
    looks_declarative,
)


class TestValidate(unittest.TestCase):
    def test_good_record(self):
        self.assertEqual(validate({"kind": "fact", "key": "项目",
                                   "value": "EEL", "confidence": 0.9}), [])

    def test_bad_kind(self):
        self.assertTrue(validate({"kind": "other", "key": "k", "value": "v"}))

    def test_empty_key_and_value(self):
        errors = validate({"kind": "fact", "key": " ", "value": " "})
        self.assertEqual(len(errors), 2)

    def test_confidence_range(self):
        self.assertTrue(validate({"kind": "fact", "key": "k", "value": "v",
                                  "confidence": 1.5}))

    def test_long_value(self):
        self.assertTrue(validate({"kind": "fact", "key": "k",
                                  "value": "x" * 400}))


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _store(self):
        return MemoryStore(self.tmp / "mem")

    def test_add_and_read(self):
        store = self._store()
        memory, errors = store.add({"kind": "fact", "key": "项目", "value": "EEL"},
                                   "user:1")
        self.assertEqual(errors, [])
        self.assertEqual(len(store.active("user:1")), 1)

    def test_invalid_rejected(self):
        store = self._store()
        memory, errors = store.add({"kind": "nope", "key": "k", "value": "v"},
                                   "user:1")
        self.assertIsNone(memory)
        self.assertTrue(errors)

    def test_same_value_not_duplicated(self):
        store = self._store()
        store.add({"kind": "fact", "key": "项目", "value": "EEL"}, "user:1")
        store.add({"kind": "fact", "key": "项目", "value": "EEL"}, "user:1")
        self.assertEqual(len(store.all("user:1")), 1)

    def test_same_key_supersedes(self):
        store = self._store()
        store.add({"kind": "preference", "key": "称呼", "value": "主人"}, "user:1")
        store.add({"kind": "preference", "key": "称呼", "value": "老板"}, "user:1")
        active = store.active("user:1")
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].value, "老板")
        # 历史没被删：两条都在，旧的那条标了 superseded_by
        self.assertEqual(len(store.all("user:1")), 2)

    def test_scope_isolation(self):
        store = self._store()
        store.add({"kind": "fact", "key": "项目", "value": "A"}, "user:1")
        store.add({"kind": "fact", "key": "项目", "value": "B"}, "user:2")
        self.assertEqual(store.active("user:1")[0].value, "A")
        self.assertEqual(store.active("user:2")[0].value, "B")

    def test_search_prefers_keyword(self):
        store = self._store()
        store.add({"kind": "fact", "key": "项目", "value": "EEL"}, "user:1")
        store.add({"kind": "preference", "key": "语气", "value": "简短"}, "user:1")
        hits = store.search("user:1", "项目")
        self.assertEqual(hits[0].key, "项目")

    def test_render_block_empty_when_no_memory(self):
        self.assertEqual(self._store().render_block("user:1"), "")

    def test_render_block_has_header(self):
        store = self._store()
        store.add({"kind": "fact", "key": "项目", "value": "EEL"}, "user:1")
        block = store.render_block("user:1", "项目")
        self.assertIn("你记得的事", block)
        self.assertNotIn("记忆层", block)
        self.assertIn("EEL", block)

    def test_mirror_to_hot(self):
        class Hot:
            def __init__(self):
                self.data = {}

            def put(self, key, value, ttl_s):
                self.data[key] = (value, ttl_s)

        hot = Hot()
        store = MemoryStore(self.tmp / "mem2", hot=hot)
        store.add({"kind": "fact", "key": "项目", "value": "EEL"}, "user:1")
        self.assertIn("memory:user:1:项目", hot.data)
        self.assertEqual(hot.data["memory:user:1:项目"][1], 7 * 24 * 3600)


class TestDescribe(unittest.TestCase):
    """agent 必须知道记忆在哪、怎么自己查，否则注入没命中就以为没有。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = MemoryStore(self.tmp / "mem")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_describe_contains_scope_but_not_storage_path(self):
        """说明书给 scope 和海马体入口，**不给文件路径**。

        会话 Agent 是"意识"：它只需要说想回忆什么；
        记忆存在哪、什么格式，是海马体的事。
        """
        text = describe_for_agent(self.store, "user:1")
        self.assertIn("user:1", text)
        self.assertIn("hippocampus_cli", text)
        self.assertNotIn(".jsonl", text,
                         "不该把存储路径和文件格式暴露给会话 Agent")
        self.assertNotIn("grep", text)

    def test_describe_teaches_need_based_lookup(self):
        """说明书要教"抛需求"，不是"翻文件"。"""
        text = describe_for_agent(self.store, "user:1")
        self.assertIn("--need", text)
        self.assertIn("hippocampus_cli recall", text)
        self.assertIn("没找到", text)
        self.assertIn("confidence", text)


class TestRules(unittest.TestCase):
    def test_declarative_detects_facts(self):
        self.assertTrue(looks_declarative("我叫小明"))
        self.assertTrue(looks_declarative("记住：以后都简短点"))
        self.assertFalse(looks_declarative("今天天气怎么样"))

    def test_extract_parses_json(self):
        def call(prompt):
            return ('{"memories":[{"kind":"fact","key":"名字","value":"小明",'
                    '"confidence":0.9}],"nothing_reason":""}')

        result = extract("我叫小明", "记住了", call)
        self.assertEqual(len(result.memories), 1)
        self.assertEqual(result.memories[0]["key"], "名字")

    def test_extract_garbage_is_error(self):
        result = extract("x", "y", lambda p: "我不太确定")
        self.assertTrue(result.error)

    def test_extract_call_failure(self):
        def boom(prompt):
            raise RuntimeError("模型挂了")

        result = extract("x", "y", boom)
        self.assertIn("抽取调用失败", result.error)

    def test_force_extract_prompt_mentions_nothing_reason(self):
        seen = {}

        def call(prompt):
            seen["prompt"] = prompt
            return '{"memories":[],"nothing_reason":"确认为提问"}'

        result = force_extract("我叫小明", call)
        self.assertIn("再检查一次", seen["prompt"])
        self.assertEqual(result.nothing_reason, "确认为提问")

    def test_debt_accumulates_only_for_declarative(self):
        debt = MemoryDebt(threshold=2)
        self.assertEqual(debt.note(0, False), "ok")
        self.assertEqual(debt.count, 0)
        self.assertEqual(debt.note(0, True), "forced")
        self.assertEqual(debt.note(0, True), "debt")
        self.assertIn("欠账", debt.hint())

    def test_debt_resets_on_save(self):
        debt = MemoryDebt(threshold=2)
        debt.note(0, True)
        self.assertEqual(debt.note(1, True), "ok")
        self.assertEqual(debt.count, 0)
        self.assertEqual(debt.hint(), "")


if __name__ == "__main__":
    unittest.main()
