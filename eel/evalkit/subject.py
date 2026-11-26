"""被评价对象（Subject）的通用接口。

三条设计约束，决定了这个模块**不 import 任何 eel 的东西**：

1. **评价系统不能依赖被评价系统的 schema。** 否则"评价别人的 skill"就退化成
   "要求别人先改成我们的格式"。
2. **不采信被评者的自述。** `Observation.ok` 只作为"它自己说成功"记录下来，
   绝不进入结果判定——判定只看评价器自己对产物的检查。
3. **主体只暴露一个能力：跑一次任务并交出产物。** 它怎么实现的（我们的
   asset 树、别人的 workflow、一个纯函数）与评价无关。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class Observation:
    """一次执行的产出。评价器只信这里面的**产物**，不信 `claimed_ok`。"""

    state: dict[str, Any] = field(default_factory=dict)
    claimed_ok: bool = False          # 主体自称成功——只记录，不采信
    steps: int = 0
    area: int = 0                     # 上下文成本（可选；缺省记 0）
    events: list[dict[str, Any]] = field(default_factory=list)  # 过程事件（可选）
    artifacts: dict[str, str] = field(default_factory=dict)     # 命名产物
    error: str = ""

    def describe(self) -> str:
        return (f"steps={self.steps} area={self.area} "
                f"claimed_ok={self.claimed_ok} artifacts={sorted(self.artifacts)}")


@runtime_checkable
class Subject(Protocol):
    """任何能"跑一次任务并交出产物"的东西。"""

    id: str

    def run(self, task: Any, seed: int = 0) -> Observation: ...


class CallableSubject:
    """把普通函数包成 Subject：别人家的 agent 只要能写成函数就能被评。

    签名：`fn(inputs: dict, seed: int) -> Observation | dict`
    返回 dict 时会被当作 `state`，`claimed_ok` 默认 False（保守）。
    """

    def __init__(self, subject_id: str, fn) -> None:
        self.id = subject_id
        self._fn = fn

    def run(self, task: Any, seed: int = 0) -> Observation:
        raw = self._fn(dict(task.inputs), seed)
        if isinstance(raw, Observation):
            return raw
        if isinstance(raw, dict):
            return Observation(state=dict(raw))
        raise TypeError(f"{self.id}: subject 必须返回 Observation 或 dict，收到 {type(raw)!r}")


class ScriptedSubject:
    """按预设脚本返回观察结果。用于测试与金丝雀——它的行为完全可预期。"""

    def __init__(self, subject_id: str, script) -> None:
        self.id = subject_id
        self._script = script  # (task, seed) -> Observation

    def run(self, task: Any, seed: int = 0) -> Observation:
        return self._script(task, seed)


class ConstantSubject:
    """永远交出同一份产物的主体——最弱的有序对照。"""

    def __init__(self, subject_id: str, state: dict[str, Any], **kwargs: Any) -> None:
        self.id = subject_id
        self._state = dict(state)
        self._kwargs = kwargs

    def run(self, task: Any, seed: int = 0) -> Observation:
        return Observation(state=dict(self._state), **self._kwargs)
