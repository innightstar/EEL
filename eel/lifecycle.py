"""冷路径状态机。

`verdict()` 只给结论，不落状态。状态机负责把结论变成可执行的生命周期：

    hot ──cold──▶ cold ──warmup 成功──▶ hot
                    │
                    └─warmup 连续失败 N 次 / revert ──▶ retired

两条设计约束：

1. **冷路径不能是单向门。** 资产"变坏"不会响亮失败，它只是不再被检索到；
   所以必须有回温通道，而且 `due_for_warmup` 只要池子里还有冷资产就至少返回 1 个
   ——配额不能被配置成 0。
2. **退役是终点，但洞察不该丢。** 退役前应已蒸馏进泛用知识（§2.8），
   于是"杀掉资产"的代价从丢经验变成降级到知识层。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable


class Status(str, Enum):
    HOT = "hot"
    COLD = "cold"
    RETIRED = "retired"


KEEP = "keep"
COLD = "cold"
REVERT = "revert"


@dataclass
class AssetState:
    asset_id: str
    status: str = Status.HOT.value
    reason: str = ""
    cold_rounds: int = 0
    warmups: int = 0
    warmup_successes: int = 0

    def is_cold(self) -> bool:
        return self.status == Status.COLD.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "status": self.status,
            "reason": self.reason,
            "cold_rounds": self.cold_rounds,
            "warmups": self.warmups,
            "warmup_successes": self.warmup_successes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AssetState":
        return cls(
            asset_id=raw["asset_id"],
            status=raw.get("status", Status.HOT.value),
            reason=raw.get("reason", ""),
            cold_rounds=int(raw.get("cold_rounds", 0)),
            warmups=int(raw.get("warmups", 0)),
            warmup_successes=int(raw.get("warmup_successes", 0)),
        )


def apply_verdict(state: AssetState, action: str, reason: str = "") -> AssetState:
    """keep / cold / revert 三种结论落到状态上。

    注意 `keep` **不会**把冷资产拉回热路径——回温只能靠一次成功的重抽，
    否则"冷热抖动"会变成常态（每次消融都 keep，就再也淘汰不掉）。
    """
    if action == KEEP:
        if state.status == Status.HOT.value:
            state.reason = reason or state.reason
        return state

    if action == COLD:
        if state.status == Status.RETIRED.value:
            return state
        state.status = Status.COLD.value
        state.reason = reason or "verdict: cold"
        return state

    if action == REVERT:
        state.status = Status.RETIRED.value
        state.reason = reason or "verdict: revert"
        return state

    raise ValueError(f"unknown verdict action {action!r}")


def apply_warmup(
    state: AssetState, success: bool, retire_after: int = 3
) -> AssetState:
    """冷资产被重抽一次的结果。"""
    if state.status != Status.COLD.value:
        return state
    state.warmups += 1
    if success:
        state.status = Status.HOT.value
        state.reason = "warmup succeeded"
        state.cold_rounds = 0
        state.warmup_successes += 1
        return state
    if state.warmups >= retire_after:
        state.status = Status.RETIRED.value
        state.reason = f"warmup failed {state.warmups}/{retire_after}"
    return state


def due_for_warmup(states: Iterable[AssetState], quota: int = 1) -> list[str]:
    """本轮该重抽哪些冷资产。

    只要还有未满失败次数的冷资产，**至少返回 1 个**——这是"不能是单向门"的
    硬保证，配额不能被配成 0。
    """
    cold = [s for s in states if s.status == Status.COLD.value]
    if not cold:
        return []
    cold.sort(key=lambda s: (-s.cold_rounds, s.asset_id))
    n = max(1, quota)
    return [s.asset_id for s in cold[:n]]


class Lifecycle:
    """状态集合 + 持久化。"""

    def __init__(self) -> None:
        self.states: dict[str, AssetState] = {}

    def state(self, asset_id: str) -> AssetState:
        if asset_id not in self.states:
            self.states[asset_id] = AssetState(asset_id=asset_id)
        return self.states[asset_id]

    def apply(self, asset_id: str, verdict_action: str, reason: str = "") -> AssetState:
        return apply_verdict(self.state(asset_id), verdict_action, reason)

    def warmup(self, asset_id: str, success: bool, retire_after: int = 3) -> AssetState:
        return apply_warmup(self.state(asset_id), success, retire_after)

    def due(self, quota: int = 1) -> list[str]:
        return due_for_warmup(self.states.values(), quota)

    def summary(self) -> dict[str, int]:
        out = {s.value: 0 for s in Status}
        for state in self.states.values():
            out[state.status] = out.get(state.status, 0) + 1
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"states": [s.to_dict() for s in self.states.values()]}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Lifecycle":
        lc = cls()
        for row in raw.get("states", []):
            state = AssetState.from_dict(row)
            lc.states[state.asset_id] = state
        return lc
