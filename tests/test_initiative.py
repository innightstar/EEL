import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.initiative import (  # noqa: E402
    Decision,
    InitiativeConfig,
    State,
    _in_quiet_hours,
    build_prompt,
    decide,
    pick_seed,
    should_speak_now,
)

NOW = 1_800_000_000.0          # 固定基准，避免测试随真实时间漂移


class TestQuietHours(unittest.TestCase):
    def test_simple_window(self):
        self.assertTrue(_in_quiet_hours(3, (0, 8)))
        self.assertFalse(_in_quiet_hours(9, (0, 8)))

    def test_cross_midnight(self):
        self.assertTrue(_in_quiet_hours(23, (22, 7)))
        self.assertTrue(_in_quiet_hours(2, (22, 7)))
        self.assertFalse(_in_quiet_hours(12, (22, 7)))

    def test_empty_window(self):
        self.assertFalse(_in_quiet_hours(3, (5, 5)))


class TestDecide(unittest.TestCase):
    def _config(self, **kw):
        base = dict(probability=1.0, min_idle_s=0, cooldown_s=0,
                    max_per_day=100, quiet_hours=(0, 0))
        base.update(kw)
        return InitiativeConfig(**base)

    def test_fires_when_everything_allows(self):
        decision = decide(self._config(), State(), NOW, NOW - 600,
                          ["在聊 Redis"], ["项目叫夜航"],
                          rng=random.Random(1))
        self.assertTrue(decision.fire)

    def test_quiet_hours_block(self):
        config = self._config(quiet_hours=(0, 24))
        decision = decide(config, State(), NOW, NOW - 600, [], [])
        self.assertFalse(decision.fire)
        self.assertIn("安静时段", decision.reason)

    def test_recent_activity_blocks(self):
        """群里刚有人说话就不插话——这是"打断"防线。"""
        decision = decide(self._config(min_idle_s=180), State(), NOW,
                          NOW - 5, [], [])
        self.assertFalse(decision.fire)
        self.assertIn("刚有人说话", decision.reason)

    def test_cooldown_blocks(self):
        state = State(day="", count_today=0, last_fired_at=NOW - 60)
        config = self._config(cooldown_s=900)
        decision = decide(config, state, NOW, NOW - 600, [], [])
        self.assertFalse(decision.fire)
        self.assertIn("冷却", decision.reason)

    def test_daily_cap(self):
        state = State(day="2026-12-11", count_today=6)
        config = self._config(max_per_day=6)
        decision = decide(config, state, NOW, NOW - 600, [], [],
                          today="2026-12-11")
        self.assertFalse(decision.fire)
        self.assertIn("上限", decision.reason)

    def test_probability_gate(self):
        config = self._config(probability=0.0)
        decision = decide(config, State(), NOW, NOW - 600, [], [])
        self.assertFalse(decision.fire)
        self.assertIn("概率", decision.reason)

    def test_day_rollover_resets_counter(self):
        state = State(day="2026-12-10", count_today=6)
        config = self._config(max_per_day=6)
        decide(config, state, NOW, NOW - 600, [], [], today="2026-12-11")
        self.assertEqual(state.count_today, 0)
        self.assertEqual(state.day, "2026-12-11")

    def test_seed_prefers_available_material(self):
        rng = random.Random(7)
        seeds = {pick_seed(rng, [], [])[0] for _ in range(50)}
        self.assertIn("time", seeds)
        self.assertNotIn("memory", seeds, "没有记忆就不该编一个由头")


class TestPrompt(unittest.TestCase):
    def test_prompt_forbids_pretending_reply(self):
        decision = Decision(True, "命中", "memory", "项目叫夜航")
        prompt = build_prompt(decision, ["甲：在吗"])
        self.assertIn("由头", prompt)
        self.assertIn("不要假装在回应某个人", prompt)
        self.assertIn("算了", prompt)

    def test_prompt_carries_context(self):
        decision = Decision(True, "命中", "recent", "在聊 Redis")
        self.assertIn("甲：在吗", build_prompt(decision, ["甲：在吗"]))

    def test_model_may_decline(self):
        self.assertFalse(should_speak_now("算了"))
        self.assertFalse(should_speak_now("算了。"))
        self.assertFalse(should_speak_now("")) 
        self.assertTrue(should_speak_now("这么晚还在改代码？"))


class TestStatePersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip(self):
        path = self.tmp / "state.json"
        State(day="2026-12-11", count_today=3, last_fired_at=123.0,
              last_text="在吗").save(path)
        loaded = State.load(path)
        self.assertEqual(loaded.count_today, 3)
        self.assertEqual(loaded.last_text, "在吗")

    def test_missing_file_is_empty_state(self):
        self.assertEqual(State.load(self.tmp / "nope.json").count_today, 0)

    def test_corrupt_file_is_empty_state(self):
        path = self.tmp / "bad.json"
        path.write_text("{不是 json", encoding="utf-8")
        self.assertEqual(State.load(path).count_today, 0)


if __name__ == "__main__":
    unittest.main()
