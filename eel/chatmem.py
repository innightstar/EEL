"""分级记忆：把上下文负载从"对话窗口"转移到"本地存储"。

## 三级，职责不同

| 级 | 位置 | 存什么 | 生命周期 |
|---|---|---|---|
| **L1 瞬时** | 模型上下文 | 系统提示 + 最近 k 轮**全文** + 更早轮的**引用行** | 每次调用重建 |
| **L2 短期** | Redis（或本地文件后端） | 会话热引用：turn_id → 摘要 + 指针，带 TTL | 分钟~小时 |
| **L3 长期** | 磁盘（`Workspace`） | 每轮**全文**、产物、可追溯的 lineage | 永久、只追加 |

要点：**L1 里不放大段历史，只放句柄**。老轮次进 L1 的是一行
`turn-12（可 recall）· 摘要…`，需要细节时按 ref 取回（L2 命中就直接给，
否则从 L3 读）。这和 EEL 的"上下文走磁盘产物"是同一条原则（C17）。

## 为什么用 EEL 的 Workspace 做 L3

因为它已经有三件必需的东西：**落盘、内容哈希、lineage**。
记忆不落盘就没有可追溯性；没有哈希就没法判断"这条记忆有没有变过"。

## 关于 Redis

生产里 L2 用 Redis（`RedisHot`，带 `ex=ttl`）。当前机器上没有 redis 模块、
6379 也不通，所以默认用 `FileHot`——**同样的接口**，TTL 用时间戳判。
换 Redis 只换后端，不改语义。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .cost import text_tokens
from .workspace import Workspace


# ---------------------------------------------------------------------------
# L2：短期记忆后端
# ---------------------------------------------------------------------------


class HotStore(Protocol):
    name: str

    def put(self, key: str, value: dict[str, Any], ttl_s: int) -> None: ...
    def get(self, key: str) -> dict[str, Any] | None: ...
    def keys(self, pattern: str = "*") -> list[str]: ...
    def drop(self, key: str) -> None: ...


@dataclass
class FileHot:
    """本地文件版 L2：一个 jsonl + 时间戳做 TTL。

    不是"降级方案"——在没有 Redis 的机器上它就是正解：接口一样，
    语义（热、易失、带过期）一样。只是共享性不如 Redis。
    """

    path: Path
    name: str = "file"

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _rows(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def _rewrite(self, rows: list[dict[str, Any]]) -> None:
        self.path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
            if rows else "", encoding="utf-8")

    def put(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        now = time.time()
        rows = [r for r in self._rows()
                if r["key"] != key and r["expires_at"] > now]
        rows.append({"key": key, "value": value, "expires_at": now + ttl_s})
        self._rewrite(rows)

    def get(self, key: str) -> dict[str, Any] | None:
        now = time.time()
        for row in self._rows():
            if row["key"] == key and row["expires_at"] > now:
                return row["value"]
        return None

    def keys(self, pattern: str = "*") -> list[str]:
        now = time.time()
        keys = [r["key"] for r in self._rows() if r["expires_at"] > now]
        if pattern in ("", "*"):
            return keys
        return [k for k in keys if k.startswith(pattern)]

    def drop(self, key: str) -> None:
        self._rewrite([r for r in self._rows() if r["key"] != key])


@dataclass
class RedisHot:
    """Redis 版 L2。**当前机器未验证**（无 redis 模块 / 6379 不通）。

    保留它是因为生产上 L2 就该是 Redis：跨进程共享、原子 TTL。
    接口与 `FileHot` 完全一致，换后端不改上层语义。
    """

    url: str = "redis://127.0.0.1:6379/0"
    name: str = "redis"
    _client: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        try:
            import redis  # type: ignore
        except ImportError as exc:      # 明确报错，不静默降级
            raise RuntimeError(
                "没有 redis 模块；请 pip install redis，或改用 FileHot") from exc
        self._client = redis.Redis.from_url(self.url, decode_responses=True)
        self._client.ping()             # 连不上就当场失败，别等到第一次读写

    def put(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        self._client.set(key, json.dumps(value, ensure_ascii=False), ex=ttl_s)

    def get(self, key: str) -> dict[str, Any] | None:
        raw = self._client.get(key)
        return json.loads(raw) if raw else None

    def keys(self, pattern: str = "*") -> list[str]:
        # Redis 的 KEYS 是 glob：`probe:` 只匹配字面量，不是前缀。
        # 我们的语义是"前缀"，所以要补 `*`——否则永远拿到空列表。
        glob = pattern or "*"
        if not any(ch in glob for ch in "*?["):
            glob += "*"
        return [k for k in self._client.keys(glob)]

    def drop(self, key: str) -> None:
        self._client.delete(key)


# ---------------------------------------------------------------------------
# 轮次与分级记忆
# ---------------------------------------------------------------------------


@dataclass
class Turn:
    id: str
    role: str                 # user / assistant / system
    text: str
    at: str = ""
    artifacts: list[str] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return text_tokens(self.text)

    @property
    def summary(self) -> str:
        """引用行里放的那一句。**明确标注可 recall**，不假装它是全文。"""
        flat = " ".join(self.text.split())
        head = flat[:48]
        return head + ("…" if len(flat) > 48 else "")


@dataclass
class MemoryConfig:
    # L1 预算是**目标**，不是保证：地板 = keep_recent_turns 的全文 + max_refs 条引用。
    # 地板超过预算时压不下去——只能靠调小 keep_recent_turns / max_refs，
    # 或者承认"这些最近的内容就是必须看到的"。别把预算当硬上限去骗自己。
    context_budget_tokens: int = 1600
    keep_recent_turns: int = 3          # L1 里保全文的最近轮数
    hot_ttl_s: int = 3600               # L2 TTL
    ref_line_tokens: int = 24           # 一条引用行的估算开销
    # L1 里最多保留几条"引用行"。没有这个上限，引用行会自己把 L1 撑回线性增长
    # （10 轮 × ~44 tokens 就是 440）——那就等于没分级。
    max_refs: int = 6


class TieredMemory:
    """三级记忆。L1 是"每次重建的窗口"，不是存储。"""

    def __init__(self, session_id: str, cold: Workspace, hot: HotStore,
                 cfg: MemoryConfig | None = None) -> None:
        self.session = session_id
        self.cold = cold
        self.hot = hot
        self.cfg = cfg or MemoryConfig()
        self.turns: list[Turn] = []          # 进程内索引（L1 的骨架）

    # ---- 写入 ----
    def _safe_put(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        """L2 只是加速层：写失败（从库只读/网络抖动）不能影响回复。

        实测踩过：主从切换后 RedisHot 连到只读从库，抛 ReadOnlyError，
        整条回复变成"（内部错误，已记录）"。
        """
        try:
            self.hot.put(key, value, ttl_s)
        except Exception as exc:
            self.hot_errors = getattr(self, "hot_errors", 0) + 1
            if self.hot_errors <= 3:
                print(f"[L2] 写入失败（已忽略）：{type(exc).__name__}: {exc}",
                      flush=True)

    def record(self, role: str, text: str,
               artifacts: list[str] | None = None) -> Turn:
        turn = Turn(id=f"turn-{len(self.turns) + 1:03d}", role=role, text=text,
                    at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                    artifacts=list(artifacts or []))
        # L3：全文落盘（唯一事实源）
        self.cold.put("turns", turn.id,
                      {"role": role, "text": text, "at": turn.at,
                       "artifacts": turn.artifacts, "session": self.session},
                      producer=f"chat:{self.session}")
        # L2：热引用（摘要 + 指针），带 TTL
        self._safe_put(turn.id, {"summary": turn.summary, "ref": f"turns/{turn.id}",
                               "session": self.session, "at": turn.at},
                     ttl_s=self.cfg.hot_ttl_s)
        self.turns.append(turn)
        return turn

    @property
    def demoted(self) -> list[str]:
        """不在 L1 里保留全文的轮次（引用行 + 折叠）。实时算，不另存计数器。"""
        recent, refs, folded = self._fold()
        return [t.id for t in (*refs, *folded)]

    # ---- 读取 ----
    def recall(self, turn_id: str) -> Turn:
        """按 ref 取回全文：L2 命中给指针，L3 给内容。"""
        turn = next((t for t in self.turns if t.id == turn_id), None)
        if turn is not None:
            return turn
        art = self.cold.get(f"turns/{turn_id}")
        return Turn(id=turn_id, role=art.payload["role"],
                    text=art.payload["text"], at=art.payload.get("at", ""),
                    artifacts=list(art.payload.get("artifacts") or []))

    def _fold(self) -> tuple[list[Turn], list[Turn], list[Turn]]:
        """把轮次折成三层：(最近全文, 引用行, 完全折叠)。

        第二层必须**有上限**：否则引用行会自己把 L1 撑回线性增长，
        那样只是把"全文"换成了"摘要"，本质没变。
        """
        keep = self.cfg.keep_recent_turns
        recent = self.turns[-keep:]
        older = [t for t in self.turns[:-keep]] if keep else list(self.turns)
        refs = older[-self.cfg.max_refs:]
        folded = older[:-len(refs)] if refs else older
        return recent, refs, folded

    def context_lines(self) -> list[str]:
        """L1 的实际内容：最近 k 轮全文 + 至多 max_refs 条引用 + 一行折叠提示。"""
        recent, refs, folded = self._fold()
        lines: list[str] = []
        for turn in recent:
            lines.append(f"[{turn.role}] {turn.text}")
        for turn in refs:
            cached = self.hot.get(turn.id)
            where = "热" if cached else "冷"
            lines.append(f"[{turn.role}] {turn.id}（{where}引用，可 recall）"
                         f"· {turn.summary}")
        if folded:
            lines.append(f"（更早的 {len(folded)} 轮已归档："
                         f"{folded[0].id}…{folded[-1].id}，可按 turn-id 取回）")
        return lines

    def context_tokens(self, assume_demoted: bool = False) -> int:
        recent, refs, folded = self._fold()
        total = sum(t.tokens for t in recent)
        total += sum(self.cfg.ref_line_tokens + text_tokens(t.summary)
                     for t in refs)
        if folded:
            total += self.cfg.ref_line_tokens
        return total

    def stats(self) -> dict[str, Any]:
        full = sum(t.tokens for t in self.turns)
        return {"turns": len(self.turns),
                "context_tokens": self.context_tokens(),
                "full_history_tokens": full,
                "demoted": len(self.demoted),
                "hot_keys": len(self.hot.keys()),
                "saving_ratio": (1 - self.context_tokens() / full) if full else 0.0}


def redis_available(url: str = "redis://127.0.0.1:6379/0",
                    timeout: float = 1.0) -> bool:
    """探测 Redis：连不上就返回 False，**不抛异常**。"""
    try:
        import redis  # type: ignore
    except ImportError:
        return False
    try:
        client = redis.Redis.from_url(url, socket_connect_timeout=timeout,
                                      socket_timeout=timeout)
        return bool(client.ping())
    except Exception:
        return False


def redis_role(url: str = "redis://127.0.0.1:6379/0") -> str:
    """返回 'master' / 'slave' / ''（连不上）。"""
    try:
        import redis  # type: ignore

        client = redis.Redis.from_url(url, decode_responses=True,
                                      socket_timeout=1.5,
                                      socket_connect_timeout=1.5)
        info = client.info("replication")
        return str(info.get("role") or "")
    except Exception:
        return ""


def sentinel_master_url(sentinels: str = "127.0.0.1:26379,127.0.0.1:26380",
                        master: str = "eel-master") -> str:
    """向 Redis Sentinel 问当前主，返回可直接用的 URL；失败返回空串。"""
    try:
        from redis.sentinel import Sentinel as RedisSentinel

        pairs = []
        for item in sentinels.split(","):
            host, _, port = item.strip().partition(":")
            pairs.append((host, int(port)))
        host, port = RedisSentinel(pairs, socket_timeout=1.5).discover_master(
            master)
        return f"redis://{host}:{port}/0"
    except Exception:
        return ""


def make_hot(path: Path | str, url: str = "redis://127.0.0.1:6379/0",
             backend: str = "auto") -> HotStore:
    """选 L2 后端：auto → Redis 可用就用 Redis，否则用本地文件。

    为什么 auto 而不是硬要 Redis：记忆层不该让整个机器人起不来。
    Redis 挂了仍能对话（退化成单机热缓存），只是跨进程共享没了。
    """
    if backend == "redis" or (backend == "auto" and redis_available(url)):
        # 连上了不等于能写：主从切换后 6379 可能是只读从库。
        # 先问哨兵要主；拿不到再自己看 role；是从库就退到文件后端，
        # 绝不把一个写不进去的后端交出去。
        master_url = sentinel_master_url()
        if master_url:
            url = master_url
        elif redis_role(url) == "slave":
            print(f"[L2] {url} 是只读从库，Redis Sentinel 不可用 → 退回文件后端",
                  flush=True)
            return FileHot(Path(path))
        return RedisHot(url=url)
    return FileHot(Path(path))
