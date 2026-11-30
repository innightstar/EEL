"""证据简报：把"评价结果"压缩成 Agent 能读的一小段话。

这是软连接的关键——**接口在简报这一层，不在指标那一层**。

现状的毛病：评价结果是"每步 trace × 每维度 × 每任务 × 基准 diff"的笛卡尔积，
硬编码去处理它，每加一个维度就要改一次规则（`GATES` / 字典序 / 并列门槛 /
瓶颈分类……已经五处了）。而真正需要决策的信息其实很少：

- 现在离基准差多少、差在哪一格；
- 成本花在哪几步；
- 最近提过什么、为什么被拒（防止重复提同一个）；
- 还有多少轮预算。

把这些压成一份简报，Agent 读简报提候选，硬层照旧用配对比较 + 基准对照裁决。
**Agent 只负责"提什么"，不负责"行不行"**——后者必须留在可复核的硬层。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Option:
    """可选项：一条候选的**一句话说明**。真正的资产变体由提案者构造。"""

    id: str
    description: str
    expected: str = ""          # 提案者自报的预期（只作参考，不作为裁决依据）


@dataclass
class Brief:
    task: str
    quality: float                       # 当前离基准的得分（1.0 = 逐格一致）
    golden_gaps: list[str] = field(default_factory=list)   # 与基准的差异（最多几条）
    area: float = 0.0
    steps: int = 0
    route: list[str] = field(default_factory=list)
    hotspots: list[dict[str, Any]] = field(default_factory=list)
    recent_rejects: list[dict[str, Any]] = field(default_factory=list)
    options: list[Option] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)

    def to_text(self) -> str:
        """给 Agent 读的形态。要短——简报的价值在于"少"，不在于"全"。"""
        lines = [
            f"任务：{self.task}",
            f"与基准的一致度：{self.quality:.2f}",
            f"成本：均面积 {self.area:.1f}，{self.steps} 步",
            f"路线：{' -> '.join(self.route) or '（空）'}",
        ]
        if self.golden_gaps:
            lines.append("与基准的差异：")
            lines += [f"  - {gap}" for gap in self.golden_gaps[:3]]
        else:
            lines.append("与基准的差异：无（可交付）")
        if self.hotspots:
            lines.append("成本热点：")
            lines += [f"  - {h['asset']} 占 {h['share']:.0%}" for h in self.hotspots[:3]]
        if self.recent_rejects:
            lines.append("最近被拒：")
            lines += [f"  - {r['id']}：{r['why']}" for r in self.recent_rejects[:3]]
        if self.options:
            lines.append("可选项：")
            for o in self.options:
                # `expected` 必须渲染。它曾经"存在但从不进简报"——
                # 后果是模型无法把选项和成本数据对上，选择退化成按位置选。
                suffix = f"（预期：{o.expected}）" if o.expected else ""
                lines.append(f"  - {o.id}：{o.description}{suffix}")
        if self.budget:
            lines.append(f"预算：{self.budget}")
        return "\n".join(lines)

    # ---- 线上形态：RPC 只传结构，不传渲染后的文本 ----
    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "quality": self.quality,
            "golden_gaps": list(self.golden_gaps),
            "area": self.area,
            "steps": self.steps,
            "route": list(self.route),
            "hotspots": [dict(h) for h in self.hotspots],
            "recent_rejects": [dict(r) for r in self.recent_rejects],
            "options": [{"id": o.id, "description": o.description,
                         "expected": o.expected} for o in self.options],
            "budget": dict(self.budget),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Brief":
        return cls(
            task=str(raw.get("task", "")),
            quality=float(raw.get("quality", 0.0)),
            golden_gaps=list(raw.get("golden_gaps") or []),
            area=float(raw.get("area", 0.0)),
            steps=int(raw.get("steps", 0)),
            route=list(raw.get("route") or []),
            hotspots=[dict(h) for h in raw.get("hotspots") or []],
            recent_rejects=[dict(r) for r in raw.get("recent_rejects") or []],
            options=[Option(o["id"], o.get("description", ""), o.get("expected", ""))
                     for o in raw.get("options") or []],
            budget=dict(raw.get("budget") or {}),
        )


def hotspots(area_by_asset: dict[str, int], top: int = 3) -> list[dict[str, Any]]:
    total = sum(area_by_asset.values()) or 1
    ranked = sorted(area_by_asset.items(), key=lambda kv: -kv[1])[:top]
    return [{"asset": k, "share": v / total} for k, v in ranked]


def build(
    task: str,
    quality: float,
    *,
    gaps: list[str] | None = None,
    area: float = 0.0,
    steps: int = 0,
    route: list[str] | None = None,
    area_by_asset: dict[str, int] | None = None,
    rejects: list[dict[str, Any]] | None = None,
    options: list[Option] | None = None,
    budget: dict[str, Any] | None = None,
) -> Brief:
    return Brief(
        task=task,
        quality=quality,
        golden_gaps=list(gaps or []),
        area=area,
        steps=steps,
        route=list(route or []),
        hotspots=hotspots(area_by_asset or {}),
        recent_rejects=list(rejects or []),
        options=list(options or []),
        budget=dict(budget or {}),
    )
