import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.explore import (  # noqa: E402
    Budget,
    Explorer,
    Topic,
    load_gaps,
    parse,
    pick_topics,
    record_gap,
)
from eel.lorebook import Lorebook  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402


class Clock:
    def __init__(self, value=1_700_000_000.0):
        self.value = value

    def __call__(self):
        return self.value


class TestPickTopics(unittest.TestCase):
    def test_gap_first(self):
        topics = pick_topics(["sqlite-vec 是什么"], [], limit=3)
        self.assertEqual(topics[0].text, "sqlite-vec 是什么")
        self.assertEqual(topics[0].reason, "自画像里的缺口")

    def test_short_gap_ignored(self):
        self.assertEqual(pick_topics(["啊"], []), [])

    def test_dedupes(self):
        topics = pick_topics(["同一个缺口"], [{"key": "同一个缺口",
                                              "value": "v",
                                              "confidence": 0.2}])
        self.assertEqual(len(topics), 1)

    def test_low_confidence_memory_picked(self):
        topics = pick_topics([], [{"key": "夜航目录", "value": "可能在 D 盘",
                                   "confidence": 0.2}], limit=2)
        self.assertTrue(any("置信度低" in t.reason for t in topics))

    def test_high_confidence_memory_skipped(self):
        self.assertEqual(pick_topics([], [{"key": "k", "value": "v",
                                           "confidence": 0.9}]), [])

    def test_limit(self):
        gaps = [f"缺口问题{i}" for i in range(10)]
        self.assertEqual(len(pick_topics(gaps, [], limit=2)), 2)


class TestParse(unittest.TestCase):
    def test_requires_source(self):
        data = parse(json.dumps({"findings": [
            {"kind": "fact", "key": "a", "value": "有来源",
             "source_url": "https://x"},
            {"kind": "fact", "key": "b", "value": "没来源"}]}))
        self.assertEqual(len(data["findings"]), 1)
        self.assertEqual(data["findings"][0]["key"], "a")

    def test_gaps_left(self):
        data = parse(json.dumps({"findings": [], "gaps_left": ["还是不懂"]}))
        self.assertEqual(data["gaps_left"], ["还是不懂"])

    def test_garbage(self):
        data = parse("我查了一下，大概是这样的")
        self.assertTrue(data.get("error"))

    def test_summary(self):
        data = parse(json.dumps({"findings": [], "summary": "学到了"}))
        self.assertEqual(data["summary"], "学到了")


class TestBudget(unittest.TestCase):
    def test_allows_until_limit(self):
        clock = Clock()
        budget = Budget(max_per_hour=2, window_s=3600)
        self.assertTrue(budget.allow(clock()))
        budget.record(clock())
        self.assertTrue(budget.allow(clock()))
        budget.record(clock())
        self.assertFalse(budget.allow(clock()))

    def test_window_expires(self):
        clock = Clock()
        budget = Budget(max_per_hour=1, window_s=3600)
        budget.record(clock())
        self.assertFalse(budget.allow(clock()))
        clock.value += 3601
        self.assertTrue(budget.allow(clock()))

    def test_remaining(self):
        clock = Clock()
        budget = Budget(max_per_hour=3)
        budget.record(clock())
        self.assertEqual(budget.remaining(clock()), 2)


class TestExplorer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.memory = MemoryStore(self.tmp / "memory")
        self.lore = Lorebook(self.tmp / "lore.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _explorer(self, reply: str, budget: Budget | None = None):
        return Explorer(ask=lambda prompt: reply, memory=self.memory,
                        lore=self.lore, scope="self",
                        budget=budget or Budget(max_per_hour=3),
                        now=self.clock, log=lambda message: None)

    def test_writes_findings(self):
        reply = json.dumps({"findings": [
            {"kind": "fact", "key": "sqlite-vec", "value": "纯 C 扩展",
             "confidence": 0.8, "source_url": "https://a"}],
            "summary": "ok"}, ensure_ascii=False)
        result = self._explorer(reply).explore(Topic("sqlite-vec", "test"))
        self.assertEqual(result.learned, 1)
        self.assertEqual(len(self.memory.active("self")), 1)
        self.assertIsNotNone(self.lore.get("sqlite-vec"))

    def test_budget_blocks_call(self):
        calls = {"n": 0}

        def ask(prompt):
            calls["n"] += 1
            return "{}"

        explorer = Explorer(ask=ask, memory=self.memory,
                            budget=Budget(max_per_hour=1), now=self.clock,
                            log=lambda m: None)
        explorer.explore(Topic("a", "test"))
        result = explorer.explore(Topic("b", "test"))
        self.assertEqual(calls["n"], 1)
        self.assertIn("预算", result.error)

    def test_call_failure_is_reported(self):
        def boom(prompt):
            raise RuntimeError("网络挂了")

        explorer = Explorer(ask=boom, memory=self.memory, now=self.clock,
                            log=lambda m: None)
        result = explorer.explore(Topic("x", "test"))
        self.assertIn("网络挂了", result.error)
        self.assertEqual(result.learned, 0)

    def test_bad_json_writes_nothing(self):
        result = self._explorer("我没查清楚").explore(Topic("x", "test"))
        self.assertEqual(result.learned, 0)
        self.assertEqual(len(self.memory.active("self")), 0)

    def test_idle_gate(self):
        explorer = Explorer(ask=lambda p: "{}", now=self.clock,
                            min_idle_s=600, idle_since=lambda: self.clock() - 10)
        self.assertFalse(explorer.idle_enough())
        explorer.idle_since = lambda: self.clock() - 1000
        self.assertTrue(explorer.idle_enough())


class TestGaps(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "gaps.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_records_when_unknown(self):
        self.assertTrue(record_gap("这个我不知道", "X 到底是什么", self.path))
        self.assertEqual(load_gaps(self.path), ["X 到底是什么"])

    def test_ignores_confident_reply(self):
        self.assertFalse(record_gap("答案是 42", "X 是什么", self.path))
        self.assertEqual(load_gaps(self.path), [])

    def test_dedupes_and_orders(self):
        record_gap("不知道", "问题甲是什么", self.path)
        record_gap("不知道", "问题乙是什么", self.path)
        record_gap("不知道", "问题甲是什么", self.path)
        self.assertEqual(load_gaps(self.path), ["问题甲是什么", "问题乙是什么"])

    def test_missing_file(self):
        self.assertEqual(load_gaps(self.tmp / "nope.jsonl"), [])


if __name__ == "__main__":
    unittest.main()
