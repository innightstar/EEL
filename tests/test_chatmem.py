import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.chat import ChatSession  # noqa: E402
from eel.chatmem import FileHot, MemoryConfig, TieredMemory  # noqa: E402
from eel.workspace import Workspace  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cold = Workspace(self.tmp / "cold")
        self.hot = FileHot(self.tmp / "hot.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestFileHot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.hot = FileHot(self.tmp / "h.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_put_get(self):
        self.hot.put("k1", {"v": 1}, ttl_s=60)
        self.assertEqual(self.hot.get("k1"), {"v": 1})

    def test_expiry(self):
        self.hot.put("k1", {"v": 1}, ttl_s=0)
        time.sleep(0.01)
        self.assertIsNone(self.hot.get("k1"), "过期的热记忆应当取不到")

    def test_put_overwrites(self):
        self.hot.put("k1", {"v": 1}, ttl_s=60)
        self.hot.put("k1", {"v": 2}, ttl_s=60)
        self.assertEqual(self.hot.get("k1"), {"v": 2})
        self.assertEqual(len(self.hot.keys()), 1)

    def test_drop(self):
        self.hot.put("k1", {"v": 1}, ttl_s=60)
        self.hot.drop("k1")
        self.assertIsNone(self.hot.get("k1"))


class TestTiers(Base):
    def test_turn_lands_in_all_three_tiers(self):
        mem = TieredMemory("s1", self.cold, self.hot)
        mem.record("user", "第一句话")
        self.assertTrue((self.tmp / "cold" / "artifacts" / "turns" / "turn-001.json").exists())
        self.assertIsNotNone(self.hot.get("turn-001"))
        self.assertIn("第一句话", mem.context_lines()[0])

    def test_old_turns_become_reference_lines(self):
        mem = TieredMemory("s1", self.cold, self.hot,
                           MemoryConfig(keep_recent_turns=1,
                                        context_budget_tokens=200))
        for i in range(6):
            mem.record("user", f"这是第 {i} 轮的一段比较长的话，用来把预算撑爆。" * 3)
        lines = mem.context_lines()
        self.assertTrue(any("可 recall" in line for line in lines[1:]),
                        "老的轮次应当变成引用行")
        self.assertGreater(mem.demoted and len(mem.demoted), 0)

    def test_context_plateaus_while_history_grows(self):
        """上下文要**平台化**，而不是硬压到预算以下。

        地板 = 最近 k 轮全文 + max_refs 条引用；预算比地板还小时压不下去。
        能验证的是：历史继续增长，上下文不再跟着涨。
        """
        mem = TieredMemory("s1", self.cold, self.hot,
                           MemoryConfig(keep_recent_turns=2,
                                        context_budget_tokens=300))
        sizes = []
        for i in range(14):
            mem.record("user", f"第 {i} 轮：这是一段普通长度的对话内容。" * 4)
            sizes.append(mem.context_tokens())
        tail = sizes[-4:]
        self.assertLessEqual(max(tail) - min(tail), 10,
                             f"后期应当平台化：{sizes}")
        self.assertGreater(mem.stats()["full_history_tokens"], max(tail) * 1.5,
                           "全文历史应当远大于上下文窗口")

    def test_demotion_keeps_data_recoverable(self):
        mem = TieredMemory("s1", self.cold, self.hot,
                           MemoryConfig(keep_recent_turns=1,
                                        context_budget_tokens=120))
        mem.record("user", "很重要的一句话：" + "细节" * 40)
        for i in range(4):
            mem.record("user", f"填充 {i} " * 20)
        self.assertTrue(mem.demoted)
        recovered = mem.recall("turn-001")
        self.assertIn("很重要的一句话", recovered.text)

    def test_recall_falls_back_to_cold(self):
        mem = TieredMemory("s1", self.cold, self.hot)
        mem.record("user", "写盘的内容")
        mem.turns.clear()                       # 模拟进程重启：L1 索引没了
        turn = mem.recall("turn-001")
        self.assertEqual(turn.text, "写盘的内容")


class TestChatSession(Base):
    def _session(self, reply: str = "好的"):
        calls = []

        def call(prompt: str) -> str:
            calls.append(prompt)
            return reply

        s = ChatSession("s1", self.cold, self.hot, call,
                        MemoryConfig(keep_recent_turns=2,
                                     context_budget_tokens=240))
        return s, calls

    def test_prompt_has_system_and_current_input(self):
        s, calls = self._session()
        out = s.say("你好")
        self.assertIn("[system]", out["prompt"])
        self.assertIn("## 当前输入", out["prompt"])
        self.assertIn("你好", out["prompt"])

    def test_reply_is_recorded_in_all_tiers(self):
        s, _ = self._session("收到")
        s.say("第一句")
        self.assertTrue((self.tmp / "cold" / "artifacts" / "turns" / "turn-002.json").exists())
        self.assertEqual(s.memory.turns[-1].role, "assistant")

    def test_context_growth_is_sublinear(self):
        s, _ = self._session()
        outs = [s.say(f"第 {i} 轮：" + "内容" * 12) for i in range(10)]
        ctx = [o["context_tokens"] for o in outs]
        self.assertLess(ctx[-1], ctx[3] * 1.6, f"上下文增长过快：{ctx}")
        self.assertGreater(s.memory.stats()["full_history_tokens"], ctx[-1],
                           "全文历史应当大于上下文窗口")

    def test_recall_by_turn_id(self):
        s, _ = self._session()
        s.say("第一句很长的话" * 10)
        turn = s.recall("turn-001")
        self.assertEqual(turn.role, "user")


if __name__ == "__main__":
    unittest.main()
