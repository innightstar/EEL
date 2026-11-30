"""跨类复用：训练成本能不能被别的任务类蹭到。

EEL 相对单点优化的核心主张就是"资产跨类复用"。但这件事一直没被计量过——
账都是按类算的，复用带来的节省没有记到任何地方。

这里用 trace 里真实存在的东西算（不估算）：

- 每条记录有 `asset_id` 和 `context_tokens` → 可以按资产归集执行成本；
- 每条记录属于某个任务的 trace → 可以按任务类归集；
- 于是「这条资产被哪几个类用过」是可查的，不是猜的。

**费用分摊的口径**：一条资产如果被 k 个类用过，它的成本按 k 均摊。这不是会计
准则，是一个明示的假设——摊薄的方式会影响结论，所以必须写在报告里。

同时区分两级复用，它们的结论完全不同：

| 层级 | 复用的东西 | 我们现在的实际情况 |
|---|---|---|
| 流级 | 同一条流被多个类调用 | 编译时按 spec 命名空间隔离（`flow.<spec>.*`），几乎不复用 |
| 工具级 | 同一个工具被多条流调用 | 高——不同技能的流常常落到同一批工具上 |

这个区分很重要：**工具是共享底座，流是按类分开的。** 如果只报"复用率很高"，
会掩盖真正的问题——流级复用没有发生。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .model import AssetSet
from .trace import TraceRecord


@dataclass
class Usage:
    asset_classes: dict[str, set[str]] = field(default_factory=dict)
    tool_classes: dict[str, set[str]] = field(default_factory=dict)
    asset_cost: dict[str, float] = field(default_factory=dict)
    class_cost: dict[str, float] = field(default_factory=dict)

    # ---- 流级 ----
    def shared_assets(self) -> dict[str, set[str]]:
        return {a: c for a, c in self.asset_classes.items() if len(c) > 1}

    def flow_reuse_ratio(self) -> float:
        if not self.asset_classes:
            return 0.0
        return len(self.shared_assets()) / len(self.asset_classes)

    # ---- 工具级 ----
    def shared_tools(self) -> dict[str, set[str]]:
        return {t: c for t, c in self.tool_classes.items() if len(c) > 1}

    def tool_reuse_ratio(self) -> float:
        if not self.tool_classes:
            return 0.0
        return len(self.shared_tools()) / len(self.tool_classes)

    def allocated(self, task_class: str) -> dict[str, float]:
        """某类按均摊口径应当承担的训练成本。"""
        total = 0.0
        for asset_id, classes in self.asset_classes.items():
            if task_class in classes:
                total += self.asset_cost.get(asset_id, 0.0) / len(classes)
        return {"allocated": total, "own": self.class_cost.get(task_class, 0.0)}

    def describe(self) -> str:
        if not self.asset_classes:
            return "没有可用 trace，无法计量复用"
        lines = [
            f"资产 {len(self.asset_classes)} 条，其中"
            f"{len(self.shared_assets())} 条跨类共享（流级复用率 "
            f"{self.flow_reuse_ratio():.0%}）",
            f"工具 {len(self.tool_classes)} 个，其中"
            f"{len(self.shared_tools())} 个跨类共享（工具级复用率 "
            f"{self.tool_reuse_ratio():.0%}）",
        ]
        for cls in sorted(self.class_cost):
            got = self.allocated(cls)
            saved = got["own"] - got["allocated"]
            lines.append(f"  {cls}: 自付 {got['own']:.0f}，按均摊应承担 "
                         f"{got['allocated']:.0f}，差额 {saved:+.0f}")
        return "\n".join(lines)


def collect(
    batches: Iterable[tuple[str, list[TraceRecord]]],
    assets: AssetSet | None = None,
) -> Usage:
    """从 (任务类, trace) 收集用量与成本。"""
    usage = Usage()
    tool_of: dict[str, str] = {}
    if assets is not None:
        for asset in assets:
            if asset.action is not None:
                tool_of[asset.id] = asset.action.tool

    for task_class, records in batches:
        for rec in records:
            aid = rec.asset_id
            if not aid or rec.outcome == "skipped":
                continue
            usage.asset_classes.setdefault(aid, set()).add(task_class)
            usage.asset_cost[aid] = usage.asset_cost.get(aid, 0.0) + rec.context_tokens
            usage.class_cost[task_class] = (
                usage.class_cost.get(task_class, 0.0) + rec.context_tokens)

            tool = tool_of.get(aid)
            if tool:
                usage.tool_classes.setdefault(tool, set()).add(task_class)
    return usage
