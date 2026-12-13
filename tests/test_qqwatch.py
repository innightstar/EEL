import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.qqwatch import QQWatch, QQWatchConfig  # noqa: E402


class MemStore:
    def __init__(self, clock):
        self.data: dict[str, tuple[str, float]] = {}
        self.clock = clock

    def _expire(self):
        now = self.clock()
        for key in [k for k, (_, exp) in self.data.items() if exp <= now]:
            del self.data[key]

    def set_ex(self, key, value, ttl_s):
        self.data[key] = (value, self.clock() + ttl_s)

    def set_nx_ex(self, key, value, ttl_s):
        self._expire()
        if key in self.data:
            return False
        self.data[key] = (value, self.clock() + ttl_s)
        return True

    def get(self, key):
        self._expire()
        item = self.data.get(key)
        return item[0] if item else None

    def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)

    def keys(self, pattern):
        import fnmatch

        self._expire()
        return [k for k in self.data if fnmatch.fnmatch(k, pattern)]


class Clock:
    def __init__(self, value=1000.0):
        self.value = value

    def __call__(self):
        return self.value


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = MemStore(self.clock)
        self.logs: list[str] = []
        self.notices: list[str] = []
        self.fallbacks: list[str] = []
        self.restarts = 0
        self.tmp = Path(tempfile.mkdtemp())

    def watcher(self, online=True, restart_ok=True, notify_ok=True, **kw):
        options = dict(offline_after=3, interval_s=0, restart_limit=2,
                       alert_cooldown_s=3600)
        options.update(kw)
        cfg = QQWatchConfig(**options)
        holder = self

        def restart():
            holder.restarts += 1
            return restart_ok

        def notify(text):
            holder.notices.append(text)
            return notify_ok

        def fallback(text):
            holder.fallbacks.append(text)
            return True

        return QQWatch(config=cfg, store=self.store,
                       probe=lambda: online, restart=restart,
                       notify=notify, fallback=fallback,
                       log=self.logs.append, now=self.clock,
                       state_path=self.tmp / "s.json", id="me")


class TestOnline(Base):
    def test_online_is_ok(self):
        self.assertEqual(self.watcher(online=True).tick(), "ok")

    def test_unknown_does_not_count_as_offline(self):
        watch = self.watcher()
        watch.probe = lambda: None
        self.assertEqual(watch.tick(), "unknown")
        self.assertEqual(self.restarts, 0)


class TestOffline(unittest.TestCase):
    def setUp(self):
        self.base = Base()
        self.base.setUp()

    def test_single_miss_is_not_alarm(self):
        watch = self.base.watcher(online=False)
        self.assertTrue(watch.tick().startswith("offline(1/3)"))
        self.assertEqual(self.base.restarts, 0)
        self.assertEqual(self.base.notices, [])

    def test_restart_after_threshold(self):
        watch = self.base.watcher(online=False, restart_ok=True)
        results = [watch.tick() for _ in range(3)]
        self.assertIn("restarted", results)
        self.assertEqual(self.base.restarts, 1)

    def test_recovery_resets_streak(self):
        watch = self.base.watcher(online=False)
        watch.tick()
        watch.probe = lambda: True
        self.assertEqual(watch.tick(), "ok")
        watch.probe = lambda: False
        self.assertTrue(watch.tick().startswith("offline(1/3)"))

    def test_alerts_when_restart_budget_exhausted(self):
        watch = self.base.watcher(online=False, restart_ok=False)
        for _ in range(3):
            watch.tick()
        # 两次重启用完 → 第三次触发报警
        for _ in range(2):
            watch.tick()
        self.assertTrue(self.base.notices or self.base.fallbacks,
                        "预算用完必须报警")

    def test_fallback_when_qq_channel_down(self):
        """QQ 掉线时 QQ 通道本来就不通——必须降级到本地通道。"""
        watch = self.base.watcher(online=False, restart_ok=False,
                                  notify_ok=False)
        for _ in range(6):
            watch.tick()
        self.assertTrue(self.base.fallbacks, "QQ 不通时必须走本地通道")
        self.assertIn("QQ 掉线", self.base.fallbacks[-1])

    def test_alert_is_throttled(self):
        watch = self.base.watcher(online=False, restart_ok=False)
        for _ in range(4):
            watch.tick()
        first = len(self.base.notices) + len(self.base.fallbacks)
        watch.tick()
        self.assertEqual(len(self.base.notices) + len(self.base.fallbacks), first)

    def test_only_one_sentinel_restarts(self):
        """三个哨兵共享状态：只允许一个执行重启。"""
        first = self.base.watcher(online=False, restart_ok=True)
        for _ in range(3):
            first.tick()
        self.store_holder = first

        second = QQWatch(
            config=QQWatchConfig(offline_after=3, interval_s=0,
                                 restart_limit=2),
            id="other",
            store=first.store, probe=lambda: False,
            restart=lambda: (_ for _ in ()).throw(AssertionError("不该再重启")),
            notify=lambda t: True, fallback=lambda t: True,
            log=self.base.logs.append, now=self.base.clock)
        second._streak = 3
        # leader 锁在 first 手里（120s ttl），second 只能报 no-leader
        self.assertEqual(second.tick(), "offline-no-leader")

    def test_interval_gate(self):
        watch = self.base.watcher(online=True, interval_s=300)
        self.assertEqual(watch.tick(), "ok")
        self.assertEqual(watch.tick(), "skip")


class TestStatePersistence(Base):
    def test_streak_survives_daemon_restart(self):
        watch = self.watcher(online=False)
        watch.tick()
        watch.tick()
        revived = self.watcher(online=False)
        self.assertEqual(revived._streak, 2, "哨兵重启不该忘记离线计数")


if __name__ == "__main__":
    unittest.main()
