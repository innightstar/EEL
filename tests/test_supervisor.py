import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.supervisor import Supervisor, SupervisorConfig, SupervisorState  # noqa: E402


class _Harness:
    """可编排的守护环境：活着/启动/报信都能按剧本变。"""

    def __init__(self, alive=True, start_ok=True, notify_ok=True):
        self.alive = alive
        self.start_ok = start_ok
        self.notify_ok = notify_ok
        self.starts = 0
        self.notices: list[str] = []
        self.logs: list[str] = []
        self.clock = 1_000_000.0

    def supervisor(self, **kw) -> Supervisor:
        config = SupervisorConfig(**kw)
        return Supervisor(
            config=config, is_alive=lambda: self.alive,
            start=self._start, notify=self._notify,
            log=self.logs.append, now=lambda: self.clock)

    def _start(self) -> bool:
        self.starts += 1
        return self.start_ok

    def _notify(self, text: str) -> bool:
        self.notices.append(text)
        return self.notify_ok


class TestHealthy(unittest.TestCase):
    def test_alive_does_nothing(self):
        harness = _Harness(alive=True)
        supervisor = harness.supervisor()
        self.assertEqual(supervisor.tick(), "ok")
        self.assertEqual(harness.starts, 0)
        self.assertEqual(harness.notices, [])


class TestRestart(unittest.TestCase):
    def test_dead_bot_is_restarted(self):
        harness = _Harness(alive=False, start_ok=True)
        supervisor = harness.supervisor(max_restarts=3)
        self.assertEqual(supervisor.tick(), "restarted")
        self.assertEqual(harness.starts, 1)

    def test_no_alert_before_threshold(self):
        """偶尔抖一下不该报信——报了就是狼来了。"""
        harness = _Harness(alive=False, start_ok=False)
        supervisor = harness.supervisor(max_restarts=3)
        for _ in range(3):
            supervisor.tick()
        self.assertEqual(harness.notices, [])

    def test_alert_after_threshold(self):
        harness = _Harness(alive=False, start_ok=False)
        supervisor = harness.supervisor(max_restarts=2)
        for _ in range(3):
            supervisor.tick()
        self.assertEqual(len(harness.notices), 1)
        self.assertIn("起不来", harness.notices[0])
        self.assertIn("连续失败", harness.notices[0])

    def test_alert_is_throttled(self):
        """一直坏不能一直报：静默期内只报一次。"""
        harness = _Harness(alive=False, start_ok=False)
        supervisor = harness.supervisor(max_restarts=1, quiet_after_alert_s=1800)
        for _ in range(10):
            supervisor.tick()
            harness.clock += 60
        self.assertEqual(len(harness.notices), 1)
        # 静默期过后再报
        harness.clock += 1800
        supervisor.tick()
        self.assertEqual(len(harness.notices), 2)

    def test_recovery_resets_counter(self):
        harness = _Harness(alive=False, start_ok=True)
        supervisor = harness.supervisor(max_restarts=1)
        supervisor.tick()
        supervisor.tick()
        self.assertGreaterEqual(supervisor.state.consecutive_failures, 1)
        harness.alive = True
        supervisor.tick()
        self.assertEqual(supervisor.state.consecutive_failures, 0)

    def test_notify_failure_is_reported(self):
        harness = _Harness(alive=False, start_ok=False, notify_ok=False)
        supervisor = harness.supervisor(max_restarts=0)
        action = supervisor.tick()
        self.assertEqual(action, "alert-failed")

    def test_backoff_grows(self):
        config = SupervisorConfig(backoff_s=(5, 15, 60))
        self.assertEqual(config.backoff(0), 5)
        self.assertEqual(config.backoff(1), 15)
        self.assertEqual(config.backoff(9), 60)


class TestStatePersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_state_survives_daemon_restart(self):
        path = self.tmp / "state.json"
        harness = _Harness(alive=False, start_ok=False)
        supervisor = Supervisor(config=SupervisorConfig(max_restarts=1),
                                is_alive=lambda: False,
                                start=lambda: False, notify=lambda t: True,
                                log=lambda m: None, now=lambda: 1000.0,
                                state_path=path)
        supervisor.tick()
        supervisor.tick()

        revived = Supervisor(config=SupervisorConfig(max_restarts=1),
                             is_alive=lambda: False,
                             start=lambda: False, notify=lambda t: True,
                             log=lambda m: None, now=lambda: 1000.0,
                             state_path=path)
        self.assertEqual(revived.state.consecutive_failures, 2,
                         "daemon 重启不该丢掉失败计数")

    def test_corrupt_state_is_ignored(self):
        path = self.tmp / "bad.json"
        path.write_text("{坏", encoding="utf-8")
        supervisor = Supervisor(config=SupervisorConfig(),
                                is_alive=lambda: True, start=lambda: True,
                                notify=lambda t: True, log=lambda m: None,
                                state_path=path)
        self.assertEqual(supervisor.state.consecutive_failures, 0)


if __name__ == "__main__":
    unittest.main()
