import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.initiative import InitiativeConfig  # noqa: E402
from eel.initiative_loop import Ticker  # noqa: E402


class _Chat:
    def __init__(self, reply="由头一开，随便说两句。"):
        self.reply = reply
        self.calls = 0

    def say(self, prompt):
        self.calls += 1
        return {"reply": self.reply}


def _config(**kw):
    base = dict(probability=1.0, min_idle_s=0, cooldown_s=0, max_per_day=3,
                quiet_hours=(0, 0), window_s=60)
    base.update(kw)
    return InitiativeConfig(**base)


class TestTicker(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.sent: list[str] = []
        self.logs: list[str] = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ticker(self, chat=None, **kw):
        return Ticker(config=_config(**kw), state_path=self.tmp / "s.json",
                      chat_for=lambda peer: chat or _Chat(),
                      send=lambda peer, text: self.sent.append(text),
                      context_for=lambda peer: ["甲：今天好热"],
                      memory_for=lambda peer: ["项目叫夜航"],
                      groups=["group-1"], rng=random.Random(1),
                      log=self.logs.append, dry_run=True)

    def test_fires_and_does_not_send_in_dry_run(self):
        ticker = self._ticker()
        decision = ticker.tick("group-1")
        self.assertTrue(decision.fire)
        self.assertEqual(self.sent, [], "dry-run 不能真的发出去")
        self.assertTrue(any("开口" in line for line in self.logs))

    def test_dry_run_still_updates_state(self):
        ticker = self._ticker(max_per_day=1)
        ticker.tick("group-1")
        state = ticker.state()
        self.assertEqual(state.count_today, 1)
        self.assertTrue(state.last_text)

    def test_cooldown_blocks_second_tick(self):
        ticker = self._ticker(cooldown_s=900)
        ticker.tick("group-1")
        second = ticker.tick("group-1")
        self.assertFalse(second.fire)
        self.assertIn("冷却", second.reason)

    def test_model_declining_means_no_send(self):
        ticker = self._ticker(chat=_Chat("算了"))
        decision = ticker.tick("group-1")
        self.assertFalse(decision.fire)
        self.assertIn("放弃", decision.reason)
        self.assertEqual(ticker.state().count_today, 0,
                         "放弃了不该计入次数")

    def test_send_failure_is_reported_not_crashing(self):
        ticker = self._ticker()
        ticker.dry_run = False      # 只有真发时才会走到发送失败
        ticker.send = lambda peer, text: (_ for _ in ()).throw(
            RuntimeError("桥挂了"))
        decision = ticker.tick("group-1")
        self.assertFalse(decision.fire)
        self.assertIn("发送失败", decision.reason)

    def test_activity_suppresses_initiation(self):
        ticker = self._ticker(min_idle_s=600)
        ticker.note_activity("group-1")
        decision = ticker.tick("group-1")
        self.assertFalse(decision.fire)
        self.assertIn("刚有人说话", decision.reason)

    def test_generation_failure_is_caught(self):
        class Broken:
            def say(self, prompt):
                raise RuntimeError("会话挂了")

        ticker = self._ticker(chat=Broken())
        decision = ticker.tick("group-1")
        self.assertFalse(decision.fire)
        self.assertIn("生成失败", decision.reason)


if __name__ == "__main__":
    unittest.main()
