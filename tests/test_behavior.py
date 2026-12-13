import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.behavior import Behaviour, State, decayed_warmth  # noqa: E402


class Clock:
    def __init__(self, value=1_700_000_000.0):
        self.value = value

    def __call__(self):
        return self.value


class TestStateDynamics(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.b = Behaviour(now=self.clock)

    def test_message_costs_energy(self):
        before = self.b.state.energy
        self.b.on_message(addressed=True, question=True)
        self.assertLess(self.b.state.energy, before)

    def test_addressed_costs_more(self):
        a = Behaviour(now=self.clock)
        b = Behaviour(now=self.clock)
        a.on_message(addressed=True, question=False)
        b.on_message(addressed=False, question=False)
        self.assertLess(a.state.energy, b.state.energy)

    def test_idle_recovers_energy(self):
        self.b.state.energy = 0.2
        self.b.state.last_interaction = self.clock()
        self.clock.value += 600            # 10 分钟
        self.b.relax()
        self.assertGreater(self.b.state.energy, 0.2)

    def test_warmth_moves_mood(self):
        self.b.on_message(addressed=True, question=False, warmth=0.3)
        self.assertGreater(self.b.state.mood, 0.1)

    def test_day_rollover_resets_turns(self):
        self.b.state.day = "2026-12-12"
        self.b.state.turns_today = 30
        self.b.state.last_interaction = self.clock()
        self.b.relax()
        self.assertLess(self.b.state.turns_today, 30)


class TestPolicy(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.b = Behaviour(now=self.clock)

    def test_tired_group_chatter_is_ignored(self):
        self.b.state.energy = 0.2
        action, reason = self.b.decide(addressed=False, question=False,
                                       group=True)
        self.assertEqual(action, "ignore")
        self.assertIn("精力", reason)

    def test_tired_addressed_is_terse(self):
        self.b.state.energy = 0.15
        action, _ = self.b.decide(addressed=True, question=True, group=False)
        self.assertEqual(action, "terse")

    def test_normal_reply(self):
        self.b.state.energy = 0.9
        self.b.state.curiosity = 0.3
        action, _ = self.b.decide(addressed=True, question=True, group=False)
        self.assertEqual(action, "reply")

    def test_curious_and_rested_initiates(self):
        self.b.state.energy = 0.9
        self.b.state.curiosity = 0.9
        action, reason = self.b.decide(addressed=False, question=False,
                                       group=True)
        self.assertEqual(action, "initiate")
        self.assertIn("好奇心", reason)

    def test_style_hint_for_terse(self):
        hint = self.b.style_hint("terse")
        self.assertIn("精力不高", hint)

    def test_style_hint_empty_for_normal(self):
        self.assertEqual(self.b.style_hint("reply"), "")


class TestPersistence(unittest.TestCase):
    def test_state_round_trip(self):
        tmp = Path(tempfile.mkdtemp())
        path = tmp / "state.json"
        clock = Clock()
        b = Behaviour(path=path, now=clock)
        b.state.energy = 0.42
        b.state.mood = -0.3
        b.on_message(addressed=True, question=False)
        reloaded = Behaviour(path=path, now=clock)
        self.assertAlmostEqual(reloaded.state.energy, b.state.energy, places=2)
        self.assertAlmostEqual(reloaded.state.mood, b.state.mood, places=2)

    def test_missing_file_is_default(self):
        tmp = Path(tempfile.mkdtemp())
        b = Behaviour(path=tmp / "nope.json")
        self.assertGreater(b.state.energy, 0.5)


class TestWarmth(unittest.TestCase):
    def test_positive(self):
        self.assertGreater(decayed_warmth("谢谢，厉害了"), 0)

    def test_negative(self):
        self.assertLess(decayed_warmth("闭嘴"), 0)

    def test_neutral(self):
        self.assertEqual(decayed_warmth("今天几号"), 0)


class TestStudyEnergy(unittest.TestCase):
    """学习要花精力，累了学不动。"""

    def setUp(self):
        self.clock = Clock()
        self.b = Behaviour(now=self.clock)

    def test_starts_full(self):
        self.assertGreater(self.b.state.study, 0.9)

    def test_can_study_when_fresh(self):
        self.assertTrue(self.b.can_study())

    def test_study_costs_energy(self):
        before = self.b.state.study
        self.b.on_study()
        self.assertLess(self.b.state.study, before)
        self.assertAlmostEqual(self.b.state.study, before - 0.28, places=2)

    def test_cannot_study_when_drained(self):
        for _ in range(4):
            self.b.on_study()
        self.assertFalse(self.b.can_study())

    def test_low_energy_blocks_study(self):
        self.b.state.energy = 0.1
        self.assertFalse(self.b.can_study())

    def test_study_recovers_slowly(self):
        self.b.on_study()
        drained = self.b.state.study
        self.b.state.last_interaction = self.clock()
        self.clock.value += 3600          # 一小时
        self.b.relax()
        self.assertGreater(self.b.state.study, drained)
        self.assertLess(self.b.state.study - drained, 0.2,
                        "恢复应该比普通精力慢")

    def test_study_satisfies_curiosity(self):
        self.b.state.curiosity = 0.9
        self.b.on_study()
        self.assertLess(self.b.state.curiosity, 0.9)

    def test_persisted(self):
        tmp = Path(tempfile.mkdtemp())
        path = tmp / "state.json"
        behaviour = Behaviour(path=path, now=self.clock)
        behaviour.on_study()
        reloaded = Behaviour(path=path, now=self.clock)
        self.assertAlmostEqual(reloaded.state.study, behaviour.state.study,
                               places=2)


if __name__ == "__main__":
    unittest.main()
