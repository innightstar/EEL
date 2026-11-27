"""技能规格 → 资产的**通用**编译器。

这一层是隔离的关键：`eel/` 里**不再有任何具体技能的知识**。技能声明放在
`specs/skills/*.json`（数据），工具实现放在 `skills/`（可执行层），
`eel/spec.py` 只做"把声明编译成流与路线"这件通用的事。

三条边界：

| 层 | 放在哪 | 允许知道什么 |
|---|---|---|
| 框架 | `eel/` | 流、路线、P/Q、断言语言——**不知道 xlsx 存在** |
| 教师声明 | `specs/skills/*.json` | 某个技能声称自己分几步（数据，不是代码） |
| 技能实现 | `skills/*.py` | 具体怎么读写文件 |

这样换一个教师技能只需要加一个 json + 一个 tools 模块，不用改框架。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model import Action, Asset, AssetKind, AssetSet, Precondition, Rationale


class SpecError(ValueError):
    """规格本身有问题（缺字段、步骤无出边等）。"""


REQUIRED_STEP_FIELDS = ("id", "tool", "claim", "writes")


@dataclass
class SkillSpec:
    id: str
    teacher: str
    source: str
    evidence: str
    declared: str
    task_class: str
    steps: list[dict[str, Any]]
    done: str = "verified is_true"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SkillSpec":
        for field in ("id", "teacher", "source", "declared", "task_class", "steps"):
            if not raw.get(field):
                raise SpecError(f"规格缺少 {field!r}")
        steps = list(raw["steps"])
        if len(steps) < 1:
            raise SpecError("规格至少要有一" "步")
        seen: set[str] = set()
        for step in steps:
            for field in REQUIRED_STEP_FIELDS:
                if field not in step:
                    raise SpecError(f"步骤缺少 {field!r}: {step.get('id')}")
            if step["id"] in seen:
                raise SpecError(f"步骤 id 重复: {step['id']}")
            seen.add(step["id"])
        return cls(
            id=raw["id"], teacher=raw["teacher"], source=raw["source"],
            evidence=raw.get("evidence", "docs"), declared=raw["declared"],
            task_class=raw["task_class"], steps=steps,
            done=raw.get("done", "verified is_true"),
        )

    @classmethod
    def load(cls, path: Path | str) -> "SkillSpec":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "teacher": self.teacher, "source": self.source,
            "evidence": self.evidence, "declared": self.declared,
            "task_class": self.task_class, "done": self.done, "steps": self.steps,
        }


def compile_spec(spec: SkillSpec, route_id: str | None = None) -> AssetSet:
    """把一份技能声明编译成资产：N 条流 + 1 条路线。

    生成的每条流都带 `why`，且 evidence 指向**教师声明**——这是"模仿"的出处，
    不是我们自己编的理由。
    """
    assets: dict[str, Asset] = {}
    children: list[str] = []
    for step in spec.steps:
        flow_id = f"flow.{spec.id}.{step['id']}"
        assets[flow_id] = Asset(
            id=flow_id, kind=AssetKind.FLOW,
            why=Rationale(
                claim=step["claim"],
                evidence=[f"skill:{spec.teacher}",
                          f"declares:{step.get('from_declaration', '')}"],
            ),
            action=Action(step["tool"], dict(step.get("args") or {})),
            reads=list(step.get("reads") or []),
            writes=list(step.get("writes") or []),
            expects=step.get("expects") or [],
            notes=f"模仿自 {spec.teacher}：{step.get('from_declaration', '')}",
        )
        children.append(flow_id)

    rid = route_id or f"route.{spec.id}"
    assets[rid] = Asset(
        id=rid, kind=AssetKind.ROUTE,
        why=Rationale(
            claim=f"把 {spec.teacher} 声明的 {len(spec.steps)} 步拆成流，使每步可校验、可消融",
            evidence=[f"skill:{spec.teacher}", f"declared:{spec.declared}"],
        ),
        entry=Precondition(all_of=[f"phase == {spec.task_class}"]),
        children=children,
        expects=spec.steps[-1].get("expects") or [],
    )
    return AssetSet(assets=assets, roots=[rid])


def load_specs(directory: Path | str) -> list[SkillSpec]:
    return [SkillSpec.load(p) for p in sorted(Path(directory).glob("*.json"))]
