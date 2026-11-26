"""任务与断言：独立于任何 agent 框架的任务描述。

关键区分：**评价用的断言 ≠ 资产的 expect**。

它们长得很像（都是 `handle == value`），但用途不同：
- 资产的 `expects` 是**被评价对象内部**的契约，主体自己声明、自己校验；
- 这里的 `Check` 是**评价者视角**的验收条件，主体不知道、也无权改。

混成一个东西，评价就被拉回到对象内部了——这正是"自评"的根源。
所以这里另起一套，只依赖 `Observation`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .subject import Observation


STATE = "state"
ARTIFACT = "artifact"
METRIC = "metric"

OPS = ("==", "!=", ">=", "<=", ">", "<", "contains")


def _resolve(obs: Observation, kind: str, handle: str) -> Any:
    if kind == METRIC:
        return getattr(obs, handle, None)
    if kind == ARTIFACT:
        return obs.artifacts.get(handle)
    # 支持点分路径
    cur: Any = obs.state
    for part in handle.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


@dataclass
class Check:
    name: str
    handle: str
    value: Any
    kind: str = STATE
    op: str = "=="
    weight: float = 1.0

    def __post_init__(self) -> None:
        if self.op not in OPS:
            raise ValueError(f"未知操作符 {self.op!r}，可用：{OPS}")
        if self.kind not in (STATE, ARTIFACT, METRIC):
            raise ValueError(f"未知断言类型 {self.kind!r}")

    def passes(self, obs: Observation) -> bool:
        actual = _resolve(obs, self.kind, self.handle)
        try:
            if self.op == "==":
                return actual == self.value
            if self.op == "!=":
                return actual != self.value
            if self.op == "contains":
                return actual is not None and self.value in actual
            if actual is None:
                return False
            if self.op == ">=":
                return actual >= self.value
            if self.op == "<=":
                return actual <= self.value
            if self.op == ">":
                return actual > self.value
            if self.op == "<":
                return actual < self.value
        except TypeError:
            return False
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "kind": self.kind, "handle": self.handle,
            "op": self.op, "value": self.value, "weight": self.weight,
        }


@dataclass
class EvalTask:
    """一个可判定的任务。`inputs` 交给主体，`checks` 留给评价者。"""

    id: str
    inputs: dict[str, Any] = field(default_factory=dict)
    checks: list[Check] = field(default_factory=list)
    max_steps: int = 20
    area_budget: int = 400
    tags: list[str] = field(default_factory=list)

    def check(self, obs: Observation) -> dict[str, bool]:
        return {c.name: c.passes(obs) for c in self.checks}

    def passed(self, obs: Observation) -> bool:
        results = self.check(obs)
        return bool(results) and all(results.values())

    def weighted_score(self, obs: Observation) -> float:
        """加权通过率。没有断言时记 0（不是 1——没标准不等于达标）。"""
        if not self.checks:
            return 0.0
        total = sum(c.weight for c in self.checks)
        got = sum(c.weight for c in self.checks if c.passes(obs))
        return got / total if total else 0.0


def task(task_id: str, **kwargs: Any) -> EvalTask:
    return EvalTask(id=task_id, **kwargs)


def check(name: str, handle: str, value: Any, **kwargs: Any) -> Check:
    return Check(name=name, handle=handle, value=value, **kwargs)


Predicate = Callable[[Observation], bool]
