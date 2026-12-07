"""看门狗：保证每个任务**一定能结束**。

## 为什么这个比"能打断"更重要

外部任务不打断（为了闭环和失败样本收集）。代价是：**一旦卡住，就永远不结束**。
所以监督层必须提供活性保证：任何任务都要在有限预算内落到某个终局。

"卡住"有四种形态，光靠 `max_steps` 只能挡住第一种：

| 形态 | 现象 | 靠什么挡 |
|---|---|---|
| **步数失控** | 每步都在做事，但永远做不完 | `max_steps` |
| **成本失控** | 步数正常，但上下文爆炸 | `max_area` |
| **原地打转** | 每步都"成功"，但状态没有新东西 | `max_idle`（无新句柄） |
| **反复同错** | 同一个失败签名字反复出现 | `max_failures` |

第三种最阴险：每一步的 outcome 都是 ok、后置条件也都满足，但**世界没有变**——
没有新的句柄产生。只看步数会以为是正常执行，跑到 max_steps 才停，
预算白烧，而且它会伪装成"任务太难"而不是"路线在打转"。

## 停止不等于失败

看门狗停下的任务记 `abandoned`，并把原因、最后状态、trace 落进失败库。
**失败样本本身是产出**——收集它们才能知道哪类任务在卡、卡在哪一步。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

STEP_LIMIT = "step_limit"
AREA_LIMIT = "area_limit"
TIME_LIMIT = "time_limit"
NO_PROGRESS = "no_progress"
REPEAT_FAILURE = "repeat_failure"


@dataclass
class Budget:
    """预算。全部可关（None = 不限），但默认值必须能兜住大多数情况。"""

    max_steps: int = 40
    max_area: int | None = 200_000
    max_seconds: float | None = 600.0
    max_idle: int = 6          # 连续几步没有新句柄就算打转
    max_failures: int = 3      # 同一失败签名重复几次就停


@dataclass
class Stop:
    reason: str
    detail: str

    def describe(self) -> str:
        return f"{self.reason}: {self.detail}"


def _signature(state: dict[str, Any]) -> str:
    raw = json.dumps(sorted(state), ensure_ascii=False).encode()
    return hashlib.sha1(raw).hexdigest()[:12]


@dataclass
class Watchdog:
    budget: Budget = field(default_factory=Budget)
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    idle: int = 0
    last_sig: str = ""
    failures: dict[str, int] = field(default_factory=dict)
    stops: list[Stop] = field(default_factory=list)

    def start(self) -> "Watchdog":
        self.started = self.clock()
        self.idle = 0
        self.last_sig = ""
        self.failures.clear()
        return self

    # ---- 每步喂一次 ----
    def check(self, state: dict[str, Any], steps: int, area: int) -> Stop | None:
        b = self.budget
        if b.max_steps is not None and steps >= b.max_steps:
            return self._stop(STEP_LIMIT, f"步数 {steps} ≥ {b.max_steps}")
        if b.max_area is not None and area >= b.max_area:
            return self._stop(AREA_LIMIT, f"面积 {area} ≥ {b.max_area}")
        if b.max_seconds is not None:
            elapsed = self.clock() - self.started
            if elapsed >= b.max_seconds:
                return self._stop(TIME_LIMIT,
                                  f"耗时 {elapsed:.0f}s ≥ {b.max_seconds:.0f}s")

        sig = _signature(state)
        if sig == self.last_sig:
            self.idle += 1
            if b.max_idle is not None and self.idle >= b.max_idle:
                return self._stop(
                    NO_PROGRESS,
                    f"连续 {self.idle} 步没有新句柄（共 {len(state)} 个）")
        else:
            self.idle = 0
            self.last_sig = sig
        return None

    # ---- 失败签名 ----
    def note_failure(self, signature: str) -> Stop | None:
        count = self.failures.get(signature, 0) + 1
        self.failures[signature] = count
        limit = self.budget.max_failures
        if limit is not None and count >= limit:
            return self._stop(REPEAT_FAILURE,
                              f"同一失败重复 {count} 次：{signature[:40]}")
        return None

    def _stop(self, reason: str, detail: str) -> Stop:
        stop = Stop(reason, detail)
        self.stops.append(stop)
        return stop


# ---------------------------------------------------------------------------
# 失败库：卡住的任务不是垃圾，是样本
# ---------------------------------------------------------------------------


def record_failure(path: Path | str, *, task_id: str, reason: str,
                   steps: int, area: int, trace: str = "",
                   detail: dict[str, Any] | None = None) -> dict[str, Any]:
    """把一次非正常结束落进失败库（jsonl，只追加）。"""
    row = {"task_id": task_id, "reason": reason, "steps": steps,
           "area": area, "trace": trace,
           "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    row.update(detail or {})
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def failure_summary(path: Path | str) -> dict[str, Any]:
    """按原因聚合，回答"我们主要在哪类问题上卡住"。"""
    target = Path(path)
    if not target.exists():
        return {"n": 0}
    rows: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    by_reason: dict[str, int] = {}
    for row in rows:
        by_reason[row.get("reason", "?")] = by_reason.get(row.get("reason", "?"), 0) + 1
    return {"n": len(rows), "by_reason": by_reason,
            "mean_steps": (sum(r.get("steps", 0) for r in rows) / len(rows))
            if rows else 0}
