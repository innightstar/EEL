"""哨兵：三节点仲裁探测，避免单点误判与脑裂。

## 为什么单个 daemon 不够

一个 daemon 自己也可能挂，而且**它一个人说了算**：

- 网络抖一下 → 它判定 bot 死了 → 重启一个健康的 bot（误杀）；
- 它自己卡住 → 没人再看 bot。

## 哨兵怎么解决

三个哨兵各自探测，把结果写进共享存储（Redis），按多数派仲裁：

| 机制 | 作用 |
|---|---|
| 心跳 `sentinel:<id>:beat`（TTL） | 知道谁还活着；过期即视为哨兵自己死了 |
| 投票 `sentinel:<id>:vote`（TTL） | 每个哨兵独立说"我看到 bot 下线的" |
| **quorum** 多数派 | 必须 ≥ quorum 个哨兵同时看到下线才动手 |
| **leader 锁**（SET NX EX） | 只有拿到锁的哨兵执行重启，避免三个同时 spawn |
| 降级 | 存活哨兵不足 quorum 时，按"存活多数"算，并记警告 |

## 为什么用 Redis 当共享层

哨兵之间要**原子**地同意一件事（谁拿锁、几票）。文件锁在 Windows 上跨进程不可靠，
Redis 的 `SET NX EX` 是原子的，且自带 TTL——锁的持有者挂了锁会自动过期。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


class Store(Protocol):
    """哨兵只需要这几个原子操作。"""

    def set_ex(self, key: str, value: str, ttl_s: int) -> None: ...
    def set_nx_ex(self, key: str, value: str, ttl_s: int) -> bool: ...
    def get(self, key: str) -> str | None: ...
    def delete(self, *keys: str) -> None: ...
    def keys(self, pattern: str) -> list[str]: ...


class RedisStore:
    def __init__(self, url: str = "redis://127.0.0.1:6379/0") -> None:
        import redis  # type: ignore

        self._client = redis.Redis.from_url(url, decode_responses=True)
        self._client.ping()

    def set_ex(self, key: str, value: str, ttl_s: int) -> None:
        self._client.set(key, value, ex=ttl_s)

    def set_nx_ex(self, key: str, value: str, ttl_s: int) -> bool:
        return bool(self._client.set(key, value, ex=ttl_s, nx=True))

    def get(self, key: str) -> str | None:
        return self._client.get(key)

    def delete(self, *keys: str) -> None:
        if keys:
            self._client.delete(*keys)

    def keys(self, pattern: str) -> list[str]:
        return list(self._client.keys(pattern))


class SentinelStore:
    """用 FailoverRedis（哨兵发现）实现 Store 协议。"""

    def __init__(self, sentinels: list[tuple[str, int]],
                 master_name: str = "eel-master") -> None:
        from .redis_failover import FailoverRedis

        self._redis = FailoverRedis(sentinels, master_name)

    def set_ex(self, key: str, value: str, ttl_s: int) -> None:
        self._redis._call("set", key, value, ex=ttl_s)

    def set_nx_ex(self, key: str, value: str, ttl_s: int) -> bool:
        return bool(self._redis._call("set", key, value, ex=ttl_s, nx=True))

    def get(self, key: str) -> str | None:
        return self._redis._call("get", key)

    def delete(self, *keys: str) -> None:
        if keys:
            self._redis._call("delete", *keys)

    def keys(self, pattern: str) -> list[str]:
        return list(self._redis._call("keys", pattern))


@dataclass
class SentinelConfig:
    interval_s: int = 10
    quorum: int = 2
    down_after_ticks: int = 2       # 本节点连续几次探测失败才投票
    beat_ttl_s: int = 35            # 心跳存活期
    vote_ttl_s: int = 30
    leader_ttl_s: int = 30
    max_restarts: int = 3
    restart_window_s: int = 300
    alert_cooldown_s: int = 1800

    def keys(self, node: str) -> dict[str, str]:
        return {"beat": f"sentinel:{node}:beat",
                "vote": f"sentinel:{node}:vote"}


LEADER_KEY = "sentinel:leader"
RESTART_KEY = "sentinel:restarts"
ALERT_KEY = "sentinel:last_alert"


@dataclass
class Sentinel:
    id: str
    config: SentinelConfig
    store: Store
    probe: Callable[[], bool]
    restart: Callable[[], bool]
    notify: Callable[[str], bool]
    log: Callable[[str], None] = print
    now: Callable[[], float] = time.time
    _down_streak: int = 0

    # ---- 心跳与投票 ----
    def _beat(self) -> None:
        self.store.set_ex(self.config.keys(self.id)["beat"], str(self.now()),
                          self.config.beat_ttl_s)

    def _vote(self, down: bool) -> None:
        key = self.config.keys(self.id)["vote"]
        if down:
            self.store.set_ex(key, str(self.now()), self.config.vote_ttl_s)
        else:
            self.store.delete(key)

    def _live_nodes(self) -> list[str]:
        nodes = []
        for key in self.store.keys("sentinel:*:beat"):
            nodes.append(key.split(":")[1])
        return nodes

    def _down_votes(self) -> int:
        return len(self.store.keys("sentinel:*:vote"))

    def required_quorum(self, live: int) -> int:
        """存活节点不足时按存活多数算——只剩一个哨兵也要能报警。"""
        if live <= 0:
            return self.config.quorum
        return min(self.config.quorum, max(1, live // 2 + 1))

    # ---- 重启与报信（只有 leader 做） ----
    def _leadership(self) -> bool:
        holder = self.store.get(LEADER_KEY)
        if holder == self.id:
            self.store.set_ex(LEADER_KEY, self.id, self.config.leader_ttl_s)
            return True
        if holder:
            return False
        return self.store.set_nx_ex(LEADER_KEY, self.id, self.config.leader_ttl_s)

    def _bump_restarts(self) -> int:
        raw = self.store.get(RESTART_KEY)
        count = int(raw or 0) + 1
        self.store.set_ex(RESTART_KEY, str(count), self.config.restart_window_s)
        return count

    def _maybe_alert(self) -> str:
        restarts = int(self.store.get(RESTART_KEY) or 0)
        raw = self.store.get(ALERT_KEY)
        last = float(raw or 0)
        if self.now() - last < self.config.alert_cooldown_s:
            return "quiet"
        if restarts <= self.config.max_restarts:
            return "gave-up"
        text = (f"[EEL] bot 起不来了。\n"
                f"哨兵仲裁：{self._down_votes()} 票判定下线，"
                f"{self.config.restart_window_s}s 内已重启 {restarts} 次。\n"
                f"日志：runs/bot.err.log、runs/sentinel-*.log")
        ok = self.notify(text)
        self.store.set_ex(ALERT_KEY, str(self.now()),
                          self.config.alert_cooldown_s)
        self.log(f"[哨兵 {self.id}] 报信{'成功' if ok else '失败'}")
        return "alerted" if ok else "alert-failed"

    # ---- 一个周期 ----
    def tick(self) -> str:
        self._beat()
        if self.probe():
            self._down_streak = 0
            self._vote(False)
            return "ok"

        self._down_streak += 1
        if self._down_streak < self.config.down_after_ticks:
            return "suspicious"

        self._vote(True)
        live = max(1, len(self._live_nodes()))
        need = self.required_quorum(live)
        votes = self._down_votes()
        if votes < need:
            return f"waiting-quorum({votes}/{need})"

        # 锁只保护**重启动作**（避免三个哨兵同时 spawn）；
        # 报信不需要锁——否则 leader 重启失败时，其余哨兵永远报不了警。
        if self._leadership():
            if self.restart():
                restarts = self._bump_restarts()
                self.log(f"[哨兵 {self.id}] 已重启（窗口内第 {restarts} 次）")
                return "restarted"
            self._bump_restarts()
        else:
            # 没拿到锁，且预算还没用完：让别人去重启，先如实报告
            if int(self.store.get(RESTART_KEY) or 0) <= self.config.max_restarts:
                return "quorum-no-leader"

        return self._maybe_alert()
