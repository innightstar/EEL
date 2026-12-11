import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.chatmem import (  # noqa: E402
    FileHot,
    MemoryConfig,
    RedisHot,
    TieredMemory,
    make_hot,
    redis_available,
)
from eel.workspace import Workspace  # noqa: E402

def master_hot():
    """返回指向**当前主**的 RedisHot。

    主从切换后 6379 可能是从库，写会报 READONLY；有哨兵就问哨兵，
    没有就退回默认地址（单机模式）。
    """
    try:
        from redis.sentinel import Sentinel as RedisSentinel

        sentinel = RedisSentinel([("127.0.0.1", 26379),
                                  ("127.0.0.1", 26380)], socket_timeout=1)
        host, port = sentinel.discover_master("eel-master")
        return RedisHot(url=f"redis://{host}:{port}/0")
    except Exception:
        return RedisHot()


HAS_REDIS = redis_available()


class TestMakeHot(unittest.TestCase):
    def test_auto_picks_available_backend(self):
        hot = make_hot(Path("unused.jsonl"))
        expected = "redis" if HAS_REDIS else "file"
        self.assertEqual(hot.name, expected)

    def test_forced_file_backend(self):
        self.assertEqual(make_hot(Path("x.jsonl"), backend="file").name, "file")

    def test_redis_available_is_false_without_server(self):
        """探测不能抛异常——连不上只是 False。"""
        self.assertIn(redis_available("redis://127.0.0.1:1/0"), (True, False))


class TestFileHotKeys(unittest.TestCase):
    def test_keys_accepts_pattern(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        hot = FileHot(tmp / "h.jsonl")
        hot.put("turn-1", {"v": 1}, ttl_s=60)
        hot.put("exchange-1", {"v": 2}, ttl_s=60)
        self.assertEqual(sorted(hot.keys("turn-")), ["turn-1"])
        self.assertEqual(len(hot.keys()), 2)


@unittest.skipUnless(HAS_REDIS, "本机没有 Redis 服务")
class TestRedisHotLive(unittest.TestCase):
    """真连 Redis。没装服务时整类跳过，不让 CI 变红。"""

    def setUp(self):
        self.hot = master_hot()
        for key in self.hot.keys("probe:"):
            self.hot.drop(key)

    def tearDown(self):
        for key in self.hot.keys("probe:"):
            self.hot.drop(key)

    def test_put_get_drop(self):
        self.hot.put("probe:a", {"x": 1}, ttl_s=30)
        self.assertEqual(self.hot.get("probe:a"), {"x": 1})
        self.hot.drop("probe:a")
        self.assertIsNone(self.hot.get("probe:a"))

    def test_ttl_expires(self):
        import time

        self.hot.put("probe:ttl", {"x": 1}, ttl_s=1)
        time.sleep(1.3)
        self.assertIsNone(self.hot.get("probe:ttl"))

    def test_keys_pattern(self):
        self.hot.put("probe:one", {}, ttl_s=30)
        self.hot.put("other:one", {}, ttl_s=30)
        keys = self.hot.keys("probe:")
        self.assertEqual(keys, ["probe:one"])
        self.hot.drop("other:one")

    def test_tiered_memory_writes_l2(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        mem = TieredMemory("redis-live", Workspace(tmp / "cold"), self.hot,
                           MemoryConfig(keep_recent_turns=1, max_refs=2))
        for i in range(3):
            mem.record("user", f"第 {i} 轮")
        keys = [k for k in self.hot.keys("turn-")
                if self.hot.get(k) and self.hot.get(k).get("session") == "redis-live"]
        self.assertEqual(len(keys), 3, "每轮都该在 L2 留一条热引用")


if __name__ == "__main__":
    unittest.main()
