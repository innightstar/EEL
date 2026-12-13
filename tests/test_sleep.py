import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.behavior import Behaviour  # noqa: E402
from eel.explore import Budget  # noqa: E402
from eel.sleep import SleepConfig, should_sleep, sleep  # noqa: E402

NOW = time.mktime(time.strptime("2026-12-14T08:00:00", "%Y-%m-%dT%H:%M:%S"))


class Clock:
    def __init__(self, value=NOW):
        self.value = value

    def __call__(self):
        return self.value


class TestShouldSleep(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.behaviour = Behaviour(now=self.clock)

    def test_short_idle_does_not_sleep(self):
        self.behaviour.state.last_interaction = NOW - 600
        self.behaviour.state.study = 0.2
        result = should_sleep(self.behaviour, SleepConfig(), NOW)
        self.assertFalse(result.slept)

    def test_long_idle_and_tired_sleeps(self):
        self.behaviour.state.last_interaction = NOW - 8 * 3600
        self.behaviour.state.study = 0.2
        result = should_sleep(self.behaviour, SleepConfig(), NOW)
        self.assertTrue(result.slept)

    def test_long_idle_but_rested_does_not_sleep(self):
        self.behaviour.state.last_interaction = NOW - 8 * 3600
        self.behaviour.state.study = 1.0
        self.assertFalse(should_sleep(self.behaviour, SleepConfig(), NOW).slept)

    def test_never_interacted(self):
        self.behaviour.state.last_interaction = 0
        self.assertFalse(should_sleep(self.behaviour, SleepConfig(), NOW).slept)


class TestSleep(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.behaviour = Behaviour(path=self.tmp / "state.json", now=self.clock)
        self.behaviour.state.last_interaction = NOW - 10 * 3600
        self.behaviour.state.study = 0.1
        self.behaviour.state.energy = 0.2
        self.behaviour.state.mood = -0.4

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sleep_restores_energy_and_study(self):
        sleep(self.behaviour, SleepConfig(), NOW)
        self.assertEqual(self.behaviour.state.study, 1.0)
        self.assertEqual(self.behaviour.state.energy, 1.0)

    def test_sleep_improves_mood(self):
        sleep(self.behaviour, SleepConfig(), NOW)
        self.assertGreater(self.behaviour.state.mood, -0.4)

    def test_sleep_is_idempotent_after_waking(self):
        sleep(self.behaviour, SleepConfig(), NOW)
        again = should_sleep(self.behaviour, SleepConfig(), NOW + 60)
        self.assertFalse(again.slept)

    def test_no_sleep_returns_unslept(self):
        self.behaviour.state.last_interaction = NOW - 60
        self.assertFalse(sleep(self.behaviour, SleepConfig(), NOW).slept)


class TestTokenBudget(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def test_charges_tokens(self):
        budget = Budget(max_per_hour=5, max_tokens_per_hour=1000)
        self.assertTrue(budget.allow(self.clock()))
        budget.charge(600, self.clock())
        self.assertEqual(budget.tokens_left(self.clock()), 400)
        budget.charge(500, self.clock())
        self.assertFalse(budget.allow(self.clock()))

    def test_window_resets(self):
        budget = Budget(max_per_hour=5, max_tokens_per_hour=1000)
        budget.charge(1000, self.clock())
        self.assertFalse(budget.allow(self.clock()))
        self.clock.value += 3601
        self.assertTrue(budget.allow(self.clock()))

    def test_count_limit_still_applies(self):
        budget = Budget(max_per_hour=1, max_tokens_per_hour=10 ** 9)
        budget.record(self.clock())
        self.assertFalse(budget.allow(self.clock()))


if __name__ == "__main__":
    unittest.main()
