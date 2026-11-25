"""评价器：客观为主，人工通道可选且可缺省。

约定（§6.7）：
- 人评缺席时**权重重新归一**，不要用客观分填坑（填坑 = 那 20% 净信息为零，
  还埋了一个"是否被人看过"的哑变量）。
- 源数据是 trace，不是分数；分数是缓存。
- 评测器必须版本化，否则改规则后历史分数不可比，且失效是静默的。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


OBJECTIVE_WEIGHT = 0.8
HUMAN_WEIGHT = 0.2


@dataclass
class Outcome:
    success: bool
    confidence: float
    steps: int
    channels: dict[str, float | None] = field(default_factory=dict)
    weights_used: dict[str, float] = field(default_factory=dict)
    evaluator_version: str = "ev-1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "confidence": self.confidence,
            "steps": self.steps,
            "channels": dict(self.channels),
            "weights_used": dict(self.weights_used),
            "evaluator_version": self.evaluator_version,
        }


def combine_channels(
    objective: float,
    human: float | None,
    objective_weight: float = OBJECTIVE_WEIGHT,
    human_weight: float = HUMAN_WEIGHT,
) -> tuple[float, dict[str, float]]:
    """按在场通道重新归一。人在场时才用 0.8/0.2，否则客观分占满。"""
    if human is None:
        return objective, {"objective": 1.0, "human": 0.0}
    total = objective_weight + human_weight
    score = (objective_weight * objective + human_weight * human) / total
    return score, {
        "objective": objective_weight / total,
        "human": human_weight / total,
    }


def objective_channel(state: dict[str, Any]) -> float:
    """客观通道：完全由 trace / 终态算出，因此可重算、可回填。"""
    if state.get("tests") == "pass":
        return 1.0
    if state.get("build") == "ok":
        return 0.6
    if state.get("build") == "fixed":
        return 0.4
    return 0.0


def evaluate(
    task: dict[str, Any],
    state: dict[str, Any],
    steps: int,
    human_score: float | None = None,
    evaluator_version: str = "ev-1",
) -> Outcome:
    """任务级评估。success 是硬信号（质量第一序），confidence 是软信号（测量权重）。"""
    objective = objective_channel(state)
    confidence, weights = combine_channels(objective, human_score)
    success = state.get("tests") == "pass"
    return Outcome(
        success=success,
        confidence=confidence,
        steps=steps,
        channels={"objective": objective, "human": human_score},
        weights_used=weights,
        evaluator_version=evaluator_version,
    )


def task_done(state: dict[str, Any]) -> bool:
    return state.get("tests") == "pass"
