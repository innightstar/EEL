"""回流通道：归档产物 → 工厂的下一步动作。

没有回流，归档就是一个只写不读的坟场：产物堆着，工厂照旧只靠人的记忆决定
下一步做什么。有了回流，"这个类当初卡在哪、卡成什么样"是可查的，于是
"要不要重新打开这个类"不再依赖谁记得。

产出是**建议**，不是动作：每个任务类给出一个下一步（补路线 / 补承诺 /
收边界 / 只蒸馏），由人决定。

四条规则（都从产物的终态推出来，不需要新信号）：

| archive 里有什么 | 说明 | 建议 |
|---|---|---|
| 有 `abandoned` | 路线覆盖不足，收不住 | **补新路线** |
| 有 `failed`（Q 违约） | 承诺写错，或工具/环境变了 | **补/改 Q** |
| 有 `revert`（资产有害） | 边界收得不够 | **收边界** |
| 只有 `retired`，无新证据 | 这个类不值得再做 | **只蒸馏，别再开** |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .artifact import ARCHIVE, ArtifactRef, ArtifactStore


NEW_ROUTE = "new_route"
HARDEN_POSTCONDITION = "harden_postcondition"
TIGHTEN_BOUNDARY = "tighten_boundary"
DISTILL_ONLY = "distill_only"

LABELS = {
    NEW_ROUTE: "补新路线（这类任务收不住）",
    HARDEN_POSTCONDITION: "补/改 Q（承诺与效应不符）",
    TIGHTEN_BOUNDARY: "收边界（资产被误用）",
    DISTILL_ONLY: "只蒸馏，别再开（重复失败无新证据）",
}


@dataclass
class ReopenCandidate:
    task_class: str
    suggested: str
    evidence: list[str] = field(default_factory=list)
    terminal_states: dict[str, int] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return LABELS.get(self.suggested, self.suggested)

    def to_dict(self) -> dict[str, object]:
        return {
            "task_class": self.task_class,
            "suggested": self.suggested,
            "label": self.label,
            "evidence": list(self.evidence),
            "terminal_states": dict(self.terminal_states),
        }

    def describe(self) -> str:
        counts = " ".join(f"{k}×{v}" for k, v in sorted(self.terminal_states.items()))
        return (f"{self.task_class:18s} → {self.label:24s} "
                f"[{counts}] 证据 {len(self.evidence)} 份")


def _terminal_counts(refs: Iterable[ArtifactRef]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ref in refs:
        if not ref.terminal_state:
            continue
        counts[ref.terminal_state] = counts.get(ref.terminal_state, 0) + 1
    return counts


def suggest_for(counts: dict[str, int]) -> str:
    """按"最该先修什么"的优先级给建议。

    优先级是有理由的：abandoned 说明**能力缺口**（再多优化也没用），
    failed 说明**契约缺口**（承诺与实际不符），revert 说明**边界缺口**。
    能力缺口最大，所以排在前面。
    """
    if counts.get("abandoned"):
        return NEW_ROUTE
    if counts.get("failed"):
        return HARDEN_POSTCONDITION
    if counts.get("revert"):
        return TIGHTEN_BOUNDARY
    return DISTILL_ONLY


def candidates(
    store: ArtifactStore,
    classes: Iterable[str] | None = None,
    archive_only: bool = True,
) -> list[ReopenCandidate]:
    """按任务类聚合归档，给出重开建议。

    `classes` 给定时只报这些类（通常是已退役/已冷掉的类），否则报所有
    在归档里出现过的类。
    """
    wanted = set(classes) if classes is not None else None
    by_class: dict[str, list[ArtifactRef]] = {}
    for ref in store.index():
        if archive_only and ref.tier != ARCHIVE:
            continue
        cls = ref.task_class or "(unknown)"
        if wanted is not None and cls not in wanted:
            continue
        by_class.setdefault(cls, []).append(ref)

    out: list[ReopenCandidate] = []
    for cls, refs in sorted(by_class.items()):
        counts = _terminal_counts(refs)
        out.append(
            ReopenCandidate(
                task_class=cls,
                suggested=suggest_for(counts),
                evidence=[r.id for r in refs],
                terminal_states=counts,
            )
        )
    # 最该开的排前面：能力缺口 > 契约缺口 > 边界缺口 > 只蒸馏
    order = {NEW_ROUTE: 0, HARDEN_POSTCONDITION: 1, TIGHTEN_BOUNDARY: 2, DISTILL_ONLY: 3}
    out.sort(key=lambda c: (order[c.suggested], -len(c.evidence), c.task_class))
    return out


def queue_text(cands: Iterable[ReopenCandidate]) -> str:
    items = list(cands)
    if not items:
        return "回流队列为空：归档里没有可重开的任务类"
    return "\n".join(c.describe() for c in items)
