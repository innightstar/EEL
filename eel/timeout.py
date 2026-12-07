"""单步超时：每个既定步骤有一个默认值，模型可以请求覆盖，但有上下界。

## 为什么是"单步"而不是"整个任务"

全局超时只有一个数，它必须同时容纳"读文件 30ms"和"跑全量聚合 90s"。
结果一定两头不讨好：紧了误杀慢步骤，松了卡死也发现不了。

单步超时把责任落到**每个既定步骤**上：谁慢，谁的预算就该大，写在声明里，
不是靠一个全局数猜。

## 模型可以改，但改不越界

模型判断默认值不合理时可以请求一个新的秒数，但：

| 约束 | 理由 |
|---|---|
| 钳到 `[min_s, max_s]` | 否则模型可以请求 0（等于跳过）或 1e9（等于没有超时） |
| 必须带理由 | 无理由的覆盖无法审计，和"悄悄放宽验收"是同一类问题（C14） |
| 覆盖被记录进 trace | 事后能回答"这一步为什么跑了 90 秒" |

## 一个诚实的限制

**线程无法被强制打断**。所以这里的超时是"事后判定"：工具跑完之后发现超了，
就把它判为失败，而不是在 60 秒那一刻把它掐断。真正的硬超时需要把工具放子进程
（`realm.py` 就是这么做的），那属于接线，不属于这一层。

说清楚这点很重要——"超时"两个字很容易让人以为到点就会停。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

DEFAULT_FILE = Path("specs") / "timeouts.json"


@dataclass
class Policy:
    default_s: float = 60.0
    min_s: float = 1.0
    max_s: float = 1800.0
    tools: dict[str, float] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Policy":
        target = Path(path) if path else DEFAULT_FILE
        if not target.exists():
            return cls()
        raw = json.loads(target.read_text(encoding="utf-8"))
        return cls(default_s=float(raw.get("default_s", 60.0)),
                   min_s=float(raw.get("min_s", 1.0)),
                   max_s=float(raw.get("max_s", 1800.0)),
                   tools={k: float(v) for k, v in (raw.get("tools") or {}).items()})

    # ---- 取默认值 ----
    def default_for(self, tool: str) -> float:
        return self.tools.get(tool, self.default_s)

    # ---- 解析请求 ----
    def resolve(self, tool: str, requested_s: float | None = None,
                reason: str = "") -> tuple[float, str]:
        """返回 (生效秒数, 说明)。说明会进 trace，空字符串表示没发生覆盖。"""
        base = self.default_for(tool)
        if requested_s is None:
            return base, ""
        try:
            wanted = float(requested_s)
        except (TypeError, ValueError):
            return base, f"忽略非法超时请求 {requested_s!r}，用默认 {base:g}s"
        if wanted <= 0:
            return base, f"忽略非正超时请求 {wanted:g}s，用默认 {base:g}s"
        bounded = max(self.min_s, min(self.max_s, wanted))
        note = f"模型请求 {wanted:g}s → 生效 {bounded:g}s"
        if wanted != bounded:
            note += f"（钳到 [{self.min_s:g}, {self.max_s:g}]）"
        if reason:
            note += f"；理由：{reason}"
        else:
            note += "；未给理由"
        return bounded, note


@dataclass
class StepTimer:
    """测一步的耗时。`clock` 可注入，便于测试。"""

    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    step_id: str = ""
    budget_s: float = 0.0

    def start(self, step_id: str, budget_s: float) -> "StepTimer":
        self.step_id = step_id
        self.budget_s = budget_s
        self.started = self.clock()
        return self

    def elapsed(self) -> float:
        return self.clock() - self.started

    def exceeded(self) -> bool:
        return self.elapsed() > self.budget_s

    def describe(self) -> str:
        return (f"{self.step_id}: {self.elapsed():.2f}s / 预算 {self.budget_s:g}s"
                + ("（超时）" if self.exceeded() else ""))


def requests_from(task: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """从任务定义里取"模型请求的覆盖"。形态：

    ```json
    "step_timeouts": {"flow.x.pivot": {"seconds": 120, "reason": "全量数据"}}
    ```
    """
    raw = task.get("step_timeouts") or {}
    out: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        for asset_id, value in raw.items():
            if isinstance(value, dict):
                out[str(asset_id)] = {"seconds": value.get("seconds"),
                                      "reason": str(value.get("reason") or "")}
            else:
                out[str(asset_id)] = {"seconds": value, "reason": ""}
    return out
