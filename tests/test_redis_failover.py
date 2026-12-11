import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.redis_failover import FailoverRedis  # noqa: E402


class FakeClient:
    def __init__(self, address, store, budget):
        self.address = address
        self.store = store
        self.budget = budget            # 共享剩余失败次数

    def _maybe_fail(self):
        if self.budget[0] > 0:
            self.budget[0] -= 1
            raise ConnectionError("主已切换")

    def set(self, key, value, ex=None, nx=False):
        self._maybe_fail()
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    def get(self, key):
        self._maybe_fail()
        return self.store.get(key)

    def delete(self, *keys):
        self._maybe_fail()
        for key in keys:
            self.store.pop(key, None)
        return len(keys)

    def keys(self, pattern):
        self._maybe_fail()
        prefix = pattern.rstrip("*")
        return [k for k in self.store if k.startswith(prefix)]


class FakeSentinels:
    def __init__(self, master=("127.0.0.1", 6379)):
        self.master = master
        self.discoveries = 0

    def discover_master(self, name):
        self.discoveries += 1
        return self.master


def make_store(fail_times=0, master=("127.0.0.1", 6379)):
    store = object.__new__(FailoverRedis)
    store._master_name = "eel-master"
    store._timeout = 2.0
    store._sentinels = FakeSentinels(master)
    store._store = {}
    store._budget = [fail_times]
    store._client = None

    def _connect():
        host, port = store._sentinels.discover_master(store._master_name)
        store._client = FakeClient((host, port), store._store, store._budget)

    store._connect = _connect
    _connect()
    return store


class TestBasics(unittest.TestCase):
    def test_put_get_roundtrip(self):
        store = make_store()
        store.put("k", {"a": 1}, ttl_s=60)
        self.assertEqual(store.get("k"), {"a": 1})

    def test_missing_key_is_none(self):
        self.assertIsNone(make_store().get("nope"))

    def test_drop(self):
        store = make_store()
        store.put("k", {"a": 1}, ttl_s=60)
        store.drop("k")
        self.assertIsNone(store.get("k"))

    def test_keys(self):
        store = make_store()
        store.put("memory:1", {"a": 1}, ttl_s=60)
        store.put("other:2", {"b": 2}, ttl_s=60)
        self.assertEqual(store.keys("memory:*"), ["memory:1"])

    def test_bad_json_is_none(self):
        store = make_store()
        store._store["broken"] = "{不是 json"
        self.assertIsNone(store.get("broken"))

    def test_name_says_sentinel(self):
        self.assertEqual(make_store().name, "redis-sentinel")


class TestFailover(unittest.TestCase):
    def test_rediscovers_after_connection_error(self):
        store = make_store(fail_times=1)
        store._sentinels.master = ("127.0.0.1", 6380)
        store.put("k", {"a": 1}, ttl_s=60)      # 第一次失败 → 重新发现 → 成功
        self.assertEqual(store.get("k"), {"a": 1})
        self.assertEqual(store.master_address(), ("127.0.0.1", 6380))

    def test_second_failure_propagates(self):
        store = make_store(fail_times=2)
        with self.assertRaises(ConnectionError):
            store.put("k", {"a": 1}, ttl_s=60)

    def test_retry_uses_new_master(self):
        store = make_store(fail_times=1)
        store._sentinels.master = ("127.0.0.1", 6380)
        store.put("k", {"a": 1}, ttl_s=60)
        self.assertEqual(store._client.address, ("127.0.0.1", 6380))


if __name__ == "__main__":
    unittest.main()
