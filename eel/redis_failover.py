"""Redis 故障转移：应用侧按哨兵发现主节点。

## 问题

主从切换后，写死 `127.0.0.1:6379` 的客户端会连到**降级成从库的旧主**：
读还能读，写直接 `READONLY`。于是"高可用"变成"看起来在，其实写不进去"。

## 做法

每次操作前向 Redis Sentinel 问"谁是主"，连错就重新发现并重试一次：

```
SENTINEL get-master-addr-by-name eel-master → (127.0.0.1, 6380)
```

## 为什么不用 redis-py 的 master_for

`master_for` 会缓存连接池；主切换后池里的连接仍指向旧主，
需要手动 `sentinel.slave_for` 之类的处理。每次重新发现虽然多一次本地调用
（Sentinel 有缓存，开销很小），但**语义简单、不会连错**——可靠性优先。
"""

from __future__ import annotations

from typing import Any


class FailoverRedis:
    """按哨兵发现主的 Redis 客户端。失败时重新发现再试一次。"""

    def __init__(self, sentinels: list[tuple[str, int]],
                 master_name: str = "eel-master",
                 timeout_s: float = 2.0) -> None:
        import redis  # type: ignore
        from redis.sentinel import Sentinel as RedisSentinel

        self._redis = redis
        self._sentinels = RedisSentinel(sentinels, socket_timeout=timeout_s)
        self._master_name = master_name
        self._timeout = timeout_s
        self._client = None
        self._connect()

    def _connect(self) -> None:
        host, port = self._sentinels.discover_master(self._master_name)
        self._client = self._redis.Redis(host=host, port=port,
                                         decode_responses=True,
                                         socket_timeout=self._timeout,
                                         socket_connect_timeout=self._timeout)

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        if self._client is None:
            self._connect()
        try:
            return getattr(self._client, method)(*args, **kwargs)
        except Exception:
            # 主可能刚切换：重新发现再试一次；还失败就如实抛出
            self._connect()
            return getattr(self._client, method)(*args, **kwargs)

    # ---- HotStore 兼容接口 ----
    @property
    def name(self) -> str:
        return "redis-sentinel"

    def master_address(self) -> tuple[str, int]:
        return self._sentinels.discover_master(self._master_name)

    def put(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        import json

        self._call("set", key, json.dumps(value, ensure_ascii=False), ex=ttl_s)

    def get(self, key: str) -> dict[str, Any] | None:
        import json

        raw = self._call("get", key)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def keys(self, pattern: str = "*") -> list[str]:
        return list(self._call("keys", pattern))

    def drop(self, *keys: str) -> None:
        if keys:
            self._call("delete", *keys)
