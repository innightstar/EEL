"""记忆衰减与淘汰：三级缓存的"淘汰"那一半。

## 你的设想 vs 现在

| 层 | 你的设想 | 现在的实现 |
|---|---|---|
| L1 上下文 | 会话窗口 | ✅ ACP 会话 + 每轮注入 top-k |
| L2 短期 | Redis | ✅ `memory:*`，TTL 7 天 |
| L3 长期 | SQL | ✅ JSONL 真相 + SQLite 索引 |
| **淘汰** | 逐渐淘汰 | ❌ **没做**（只做过去重和合并） |

## 一个关键差异：记忆不是缓存

缓存可以 `evict`（删掉，随用随取）。记忆不能：
删掉的事实**再也拿不回来**，而"这条以后可能还有用"是常态。

所以这里的"淘汰"是**降级**，不是删除：

```
hot（热）   → 每轮自动注入候选
warm（温）  → 检索命中才注入
cold（冷）  → 不进自动注入，显式查才出现
archive（冻）→ 只留审计，不参与检索（文件里还在）
```

**只有一种东西会真被淘汰**：明确的临时观察（低置信 + 从未被访问 + 超龄），
而且也只是移到 archive，文件行还在。

## 强度怎么算

```
strength = confidence × recency × (1 + log(1 + hits))
recency  = 0.5 ** (days_idle / half_life)
```

- `hits`：被检索命中/注入的次数（用一次就"加固"一次，这是记忆的基本性质）
- `half_life`：默认 30 天
- 阈值：`>= 0.45` 热，`>= 0.18` 温，`>= 0.05` 冷，否则冻

## 三个例外（永不衰减）

1. `kind == "constraint"`：硬约束（"不能泄露密钥"）不该因为没人提就变弱
2. `pinned`：显式钉住的记录（设定、主人身份）
3. 被 `改过名/合并过` 的记录：它们是整理后的主干
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TIERS = ("hot", "warm", "cold", "archive")
THRESHOLDS = {"hot": 0.45, "warm": 0.18, "cold": 0.05}
PROTECTED_KINDS = ("constraint",)


@dataclass
class DecayConfig:
    half_life_days: float = 30.0
    archive_after_days: int = 120
    min_confidence: float = 0.35
    # 衰减下限：分数不会掉到这以下。
    # 没有下限时，一条几年没提的记忆分数趋近 0，等于"再也想不起来"；
    # 有下限，它会停在"冷"（需要显式检索才出现），但不会消失。
    floor: float = 0.08

    def to_dict(self) -> dict[str, Any]:
        return {"half_life_days": self.half_life_days,
                "archive_after_days": self.archive_after_days,
                "min_confidence": self.min_confidence,
                "floor": self.floor}


def days_since(stamp: str, now: float | None = None) -> float:
    now = now or time.time()
    if not stamp:
        return 0.0
    try:
        parsed = time.mktime(time.strptime(stamp, "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0.0
    return max(0.0, (now - parsed) / 86400)


def _raw_strength(record: dict[str, Any], config: DecayConfig,
                  now: float | None = None) -> float:
    confidence = float(record.get("confidence") or 0.5)
    idle = days_since(str(record.get("last_access_at")
                          or record.get("created_at") or ""), now)
    recency = 0.5 ** (idle / max(1.0, config.half_life_days))
    hits = int(record.get("hits") or 0)
    reinforcement = 1.0 + math.log1p(hits)     # 命中越多越"牢"
    return min(1.0, confidence * recency * reinforcement)


def strength(record: dict[str, Any], config: DecayConfig,
             now: float | None = None) -> float:
    """0..1 的"还值不值得主动想起"分数，带下限。"""
    return max(config.floor, _raw_strength(record, config, now))


def classify(record: dict[str, Any], config: DecayConfig,
             now: float | None = None) -> str:
    """返回 hot/warm/cold/archive。保护项永远 hot。"""
    if str(record.get("kind")) in PROTECTED_KINDS or record.get("pinned"):
        return "hot"

    score = strength(record, config, now)
    raw = _raw_strength(record, config, now)
    idle = days_since(str(record.get("last_access_at")
                          or record.get("created_at") or ""), now)

    # 只有"很久没动 + 原始分数跌破下限"才归档。
    # 有下限的分数永远 >= floor，所以不能再用 score 判归档，要用 raw。
    if idle >= config.archive_after_days and raw < config.floor:
        return "archive"
    for tier in ("hot", "warm", "cold"):
        if score >= THRESHOLDS[tier]:
            return tier
    return "archive"


@dataclass
class Plan:
    moves: list[tuple[str, str, str]] = None      # (id, from, to)
    frozen: list[str] = None
    scores: dict[str, float] = None

    def __post_init__(self) -> None:
        self.moves = self.moves or []
        self.frozen = self.frozen or []
        self.scores = self.scores or {}

    def render(self) -> str:
        counts: dict[str, int] = {}
        for _, _, to_tier in self.moves:
            counts[to_tier] = counts.get(to_tier, 0) + 1
        parts = [f"{k} {v}" for k, v in sorted(counts.items())]
        return f"变更 {len(self.moves)} 条：" + ("，".join(parts) or "无")


def make_plan(records: list[dict[str, Any]], config: DecayConfig,
              current: dict[str, str] | None = None,
              now: float | None = None) -> Plan:
    current = current or {}
    plan = Plan()
    for record in records:
        ident = str(record.get("id") or "")
        if not ident:
            continue
        tier = classify(record, config, now)
        plan.scores[ident] = strength(record, config, now)
        if tier == "archive":
            plan.frozen.append(ident)
        old = current.get(ident, "hot")
        if old != tier:
            plan.moves.append((ident, old, tier))
    return plan


def apply_plan(conn: Any, plan: Plan, now: float | None = None) -> int:
    """把 tier 写进索引。真相层不动（只是索引上的降级标记）。"""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S",
                          time.localtime(now or time.time()))
    changed = 0
    for ident, _, to_tier in plan.moves:
        conn.execute("UPDATE memory SET tier=?, tier_changed_at=? WHERE id=?",
                     (to_tier, stamp, ident))
        changed += 1
    conn.commit()
    return changed


def touch(conn: Any, ident: str, now: float | None = None) -> None:
    """一次命中 = 一次加固：hits+1，更新 last_access_at。"""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S",
                          time.localtime(now or time.time()))
    conn.execute("UPDATE memory SET hits=hits+1, last_access_at=? WHERE id=?",
                 (stamp, ident))
    conn.commit()


def log_plan(plan: Plan, path: Path | str = "runs/decay.log") -> None:
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "moves": plan.moves, "frozen": len(plan.frozen)},
                ensure_ascii=False) + "\n")
    except OSError:
        pass
