"""技能卡：对**外部** skill / agent 做静态契约评估。

为什么需要它：真实的开源 skill 大多不能在这里执行（Voyager 要 Minecraft、AWM 要
浏览器、SEAL 要训练）。但"能不能执行"和"能不能评估"是两件事——我们至少可以问：

> 它**声明**的能力，覆盖了任务要求的产物吗？

这叫**声明覆盖度**，不是执行结果。为了让这两者不被混为一谈，卡片必须带
**证据等级**，且等级决定结论的措辞：

| 等级 | 含义 | 能得出的结论 |
|---|---|---|
| `executed` | 我们真的跑过 | 可以谈"能力" |
| `docs` | 读过它的公开文档/描述 | 只能谈"声明" |
| `listing` | 只看到仓库目录名 | 只能谈"存在性与命名意图" |

再把"不适用"和"零分"分开：一个 Minecraft skill 在"文档产出"任务上是 **N/A**，
不是 0 分。混成 0 分就会得出"Voyager 很差"这种荒谬结论。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


EXECUTED = "executed"
DOCS = "docs"
LISTING = "listing"

EVIDENCE_LEVELS = (EXECUTED, DOCS, LISTING)
EVIDENCE_RANK = {EXECUTED: 0, DOCS: 1, LISTING: 2}


@dataclass
class SkillCard:
    """一张技能卡：它声称能产出什么、需要什么、证据有多硬。"""

    id: str
    name: str
    source: str                      # 必须给可核查的来源
    evidence: str                    # executed / docs / listing
    domain: str                      # code / document / web / embodied ...
    produces: list[str] = field(default_factory=list)
    requires: list[str] = field(default_factory=list)
    notes: str = ""

    def __post_init__(self) -> None:
        if self.evidence not in EVIDENCE_LEVELS:
            raise ValueError(f"{self.id}: 未知证据等级 {self.evidence!r}，可用 {EVIDENCE_LEVELS}")
        if not self.source:
            raise ValueError(f"{self.id}: 卡片必须写明来源，否则结论无法核查")
        if not self.domain:
            raise ValueError(f"{self.id}: 必须声明适用域")

    @property
    def claim_strength(self) -> str:
        """这张卡最多能支撑什么强度的结论。"""
        if self.evidence == EXECUTED:
            return "能力"
        if self.evidence == DOCS:
            return "声明"
        return "存在性与命名意图"

    def covers(self, required: Iterable[str]) -> bool:
        required = list(required)
        return bool(required) and set(required) <= set(self.produces)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "source": self.source,
            "evidence": self.evidence, "domain": self.domain,
            "produces": list(self.produces), "requires": list(self.requires),
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SkillCard":
        return cls(
            id=raw["id"], name=raw["name"], source=raw["source"],
            evidence=raw["evidence"], domain=raw["domain"],
            produces=list(raw.get("produces") or []),
            requires=list(raw.get("requires") or []),
            notes=raw.get("notes", ""),
        )


@dataclass
class CoverageTask:
    """静态评估用的任务：只要产物清单，不需要输入现场。"""

    id: str
    domain: str
    required: list[str] = field(default_factory=list)


@dataclass
class CoverageRow:
    card: SkillCard
    in_domain: int
    covered: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)

    @property
    def applicable(self) -> bool:
        return self.in_domain > 0

    @property
    def score(self) -> float | None:
        """不做分母为 0 的除法：不适用返回 None，而不是 0。"""
        if not self.applicable:
            return None
        return len(self.covered) / self.in_domain

    def describe(self) -> str:
        if not self.applicable:
            return f"{self.card.name:24s} N/A（该卡不声明适用此域）"
        return (f"{self.card.name:24s} {len(self.covered)}/{self.in_domain} "
                f"[{self.card.evidence}] 覆盖={self.covered} 缺={self.missed}")


def load_cards(directory: Path | str) -> list[SkillCard]:
    cards: list[SkillCard] = []
    for path in sorted(Path(directory).glob("*.json")):
        cards.append(SkillCard.from_dict(json.loads(path.read_text(encoding="utf-8"))))
    return cards


def coverage(cards: Iterable[SkillCard], tasks: Iterable[CoverageTask]) -> list[CoverageRow]:
    task_list = list(tasks)
    rows: list[CoverageRow] = []
    for card in cards:
        in_domain_tasks = [t for t in task_list if t.domain == card.domain]
        row = CoverageRow(card=card, in_domain=len(in_domain_tasks))
        for task in in_domain_tasks:
            if card.covers(task.required):
                row.covered.append(task.id)
            else:
                row.missed.append(task.id)
        rows.append(row)
    # 适用且覆盖高的排前面，不适用的沉底——避免把 N/A 混进排名
    rows.sort(key=lambda r: (not r.applicable, -(r.score or 0.0), r.card.name))
    return rows


def matrix_text(rows: Iterable[CoverageRow]) -> str:
    return "\n".join(r.describe() for r in rows)


def evidence_caveat(cards: Iterable[SkillCard]) -> str:
    """把"这批结论能说到什么程度"显式写出来。"""
    levels = {c.evidence for c in cards}
    if levels == {EXECUTED}:
        return "全部为执行结果，可谈能力。"
    parts = []
    if EXECUTED in levels:
        parts.append(f"{EXECUTED}: 可谈能力")
    if DOCS in levels:
        parts.append(f"{DOCS}: 只能谈声明")
    if LISTING in levels:
        parts.append(f"{LISTING}: 只能谈存在性与命名意图")
    return "证据等级混合 → " + "；".join(parts) + "。**本报告不含任何执行结果。**"
