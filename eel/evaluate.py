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


def objective_channel(state: dict[str, Any], done_expr: Any = None) -> float:
    """客观通道：完全由 trace / 终态算出，因此可重算、可回填。

    注意 1.0 的判据是**任务自己声明的完成条件**，不再是写死的 `tests == pass`。
    下面两档（build ok / fixed）是玩具域的中间分，仅作向后兼容的部分分。
    """
    if task_done(state, done_expr):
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
    done_expr: Any = None,
) -> Outcome:
    """任务级评估。success 是硬信号（质量第一序），confidence 是软信号（测量权重）。"""
    if done_expr is None:
        done_expr = task.get("done")
    objective = objective_channel(state, done_expr)
    confidence, weights = combine_channels(objective, human_score)
    success = task_done(state, done_expr)
    return Outcome(
        success=success,
        confidence=confidence,
        steps=steps,
        channels={"objective": objective, "human": human_score},
        weights_used=weights,
        evaluator_version=evaluator_version,
    )


def task_done(state: dict[str, Any], expr: Any = None) -> bool:
    """任务是否完成。

    以前这里写死 `state["tests"] == "pass"`——那是**玩具域**的判据，却进了核心。
    换到技能模仿域（完成标志是 `verified`）时，路线跑完、每步后置条件都过，
    却被判 "route finished but task not done"，白跑一遍才发现。

    现在由任务自己声明完成条件（复用断言语言），默认值保持向后兼容。
    """
    import assertlang

    return assertlang.evaluate(assertlang.parse(expr or "tests == pass"), state).ok
