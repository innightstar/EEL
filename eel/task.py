"""任务契约：任务本身就是一个资产 `{P} task {Q}`。

三个部分各解决一件事：

- `intent`     不可变的原始需求。它是**纠偏的参照系**，也是验收时唯一的对齐目标。
               它必须与轨迹长度无关——否则任务跑得越久，越没人能说清当初要做什么。
- `acceptance` 任务级 Q：把需求翻译成**可判定的断言**。没有它，"与原始需求对应"
               只能靠人读一遍再点头，机器无从检查。
- `budget`     不收敛的判据。注意目标是**可判定不收敛**，不是"确保收敛"——
               开放式任务没有收敛保证，你能拿到的是"发散时能识别、能退出"。

`required_artifacts` 是验收的证据包：只有断言通过 + 证据存在且可读，才算真正完成。
光有 Q 只能证明"系统自己认为对了"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .verify import check_expects, describe_failures


@dataclass
class TaskContract:
    id: str
    intent: str
    acceptance: dict[str, Any] = field(default_factory=dict)
    max_steps: int = 20
    max_area: int | None = None          # 上下文面积预算（token 计）
    required_artifacts: list[str] = field(default_factory=list)

    def unmet(self, state: dict[str, Any]) -> dict[str, dict[str, Any]]:
        _ok, failures = check_expects(self.acceptance, state)
        return failures

    def satisfied(self, state: dict[str, Any]) -> bool:
        return not self.unmet(state)

    def describe_unmet(self, state: dict[str, Any]) -> str:
        return describe_failures(self.unmet(state))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "intent": self.intent,
            "acceptance": dict(self.acceptance),
            "max_steps": self.max_steps,
            "max_area": self.max_area,
            "required_artifacts": list(self.required_artifacts),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "TaskContract":
        return cls(
            id=raw["id"],
            intent=raw.get("intent", ""),
            acceptance=dict(raw.get("acceptance") or {}),
            max_steps=int(raw.get("max_steps", 20)),
            max_area=None if raw.get("max_area") is None else int(raw["max_area"]),
            required_artifacts=list(raw.get("required_artifacts") or []),
        )


def contract_from_task(task: dict[str, Any]) -> TaskContract | None:
    """任务字典里带 `contract` 就用它，否则按无契约处理（向后兼容）。"""
    raw = task.get("contract")
    if not raw:
        return None
    if isinstance(raw, TaskContract):
        return raw
    return TaskContract.from_dict(raw)
