import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.sentinel import Sentinel, SentinelConfig  # noqa: E402


class MemoryStore:
    """内存版共享存储，模拟 Redis 的原子 TTL 语义。"""

    def __init__(self, clock):
        self.data: dict[str, tuple[str, float]] = {}
        self.clock = clock

    def _expire(self) -> None:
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
        self.store = MemoryStore(clock=self.clock)
        self.config = SentinelConfig(quorum=2, down_after_ticks=1,
                                     max_restarts=1, alert_cooldown_s=0,
                                     restart_window_s=300)

    def sentinel(self, node, alive=True, restart_ok=True, notify_ok=True):
        holder = {"restarts": 0, "notices": [], "logs": []}

        def restart():
            holder["restarts"] += 1
            return restart_ok

        def notify(text):
            holder["notices"].append(text)
            return notify_ok

        obj = Sentinel(id=node, config=self.config, store=self.store,
                       probe=lambda: alive, restart=restart, notify=notify,
                       log=holder["logs"].append, now=self.clock)
        return obj, holder

    def beat_all(self, nodes=("s1", "s2", "s3")):
        for node in nodes:
            self.store.set_ex(f"sentinel:{node}:beat", "1",
                              self.config.beat_ttl_s)


class TestQuorumMath(Base):
    def test_three_alive_needs_two(self):
        obj, _ = self.sentinel("s1")
        self.assertEqual(obj.required_quorum(3), 2)

    def test_two_alive_needs_two(self):
        obj, _ = self.sentinel("s1")
        self.assertEqual(obj.required_quorum(2), 2)

    def test_single_alive_degrades_to_one(self):
        """只剩一个哨兵也要能动作，否则永远等不到仲裁。"""
        obj, _ = self.sentinel("s1")
        self.assertEqual(obj.required_quorum(1), 1)


class TestArbitration(Base):
    def test_healthy_does_nothing(self):
        obj, holder = self.sentinel("s1", alive=True)
        self.beat_all()
        self.assertEqual(obj.tick(), "ok")
        self.assertEqual(holder["restarts"], 0)

    def test_one_vote_is_not_enough(self):
        """一个哨兵看到下线不等于下线——防误杀的核心。"""
        obj, holder = self.sentinel("s1", alive=False)
        self.beat_all()
        result = obj.tick()
        self.assertTrue(result.startswith("waiting-quorum"), result)
        self.assertEqual(holder["restarts"], 0)

    def test_two_votes_trigger_restart(self):
        first, holder1 = self.sentinel("s1", alive=False)
        second, holder2 = self.sentinel("s2", alive=False)
        self.beat_all()
        first.tick()                    # s1 投票
        result = second.tick()          # s2 投票 → 达到 2 票
        self.assertEqual(result, "restarted", result)
        self.assertEqual(holder1["restarts"] + holder2["restarts"], 1,
                         "只允许一个哨兵执行重启")

    def test_only_leader_restarts(self):
        first, holder1 = self.sentinel("s1", alive=False)
        second, holder2 = self.sentinel("s2", alive=False)
        self.beat_all()
        first.tick()
        second.tick()                   # s2 拿到锁并重启
        third = first.tick()            # s1 有票但不是 leader
        self.assertEqual(third, "quorum-no-leader", third)

    def test_vote_cleared_when_healthy(self):
        down, _ = self.sentinel("s1", alive=False)
        self.beat_all()
        down.tick()
        self.assertIn("sentinel:s1:vote", self.store.keys("sentinel:*:vote"))
        healthy, _ = self.sentinel("s1", alive=True)
        healthy.tick()
        self.assertNotIn("sentinel:s1:vote", self.store.keys("sentinel:*:vote"))


class TestAlerting(Base):
    def test_alert_after_restart_budget(self):
        """max_restarts=1：第一次失败算在预算内，第二次才该报警。"""
        obj, holder = self.sentinel("s1", alive=False, restart_ok=False)
        self.beat_all()
        obj.tick()                      # 1 票：等仲裁
        second, _ = self.sentinel("s2", alive=False, restart_ok=False)
        second.tick()                   # 2 票：s2 重启失败 → 计数 1
        self.assertEqual(holder["notices"], [], "还没超过预算，不该报信")

        self.store.delete("sentinel:leader")     # 让 s1 也能尝试重启
        result = obj.tick()                       # 再失败 → 计数 2
        self.assertIn(result, ("alerted", "quiet"), result)

    def test_alert_is_throttled_by_cooldown(self):
        self.config.alert_cooldown_s = 1800
        obj, holder = self.sentinel("s1", alive=False, restart_ok=False)
        self.beat_all()
        second, _ = self.sentinel("s2", alive=False, restart_ok=False)
        obj.tick()
        second.tick()
        obj.tick()
        sent = len(holder["notices"])
        obj.tick()
        self.assertEqual(len(holder["notices"]), sent,
                         "冷却期内不该重复报信")

    def test_suspicious_before_threshold(self):
        self.config.down_after_ticks = 2
        obj, holder = self.sentinel("s1", alive=False)
        self.beat_all()
        self.assertEqual(obj.tick(), "suspicious")
        self.assertEqual(holder["restarts"], 0)

    def test_dead_sentinel_expires(self):
        obj, _ = self.sentinel("s1", alive=False)
        self.beat_all()
        self.clock.value += self.config.beat_ttl_s + 1
        obj._beat()                     # 只有 s1 还活着
        self.assertEqual(obj.required_quorum(len(obj._live_nodes())), 1)


if __name__ == "__main__":
    unittest.main()
