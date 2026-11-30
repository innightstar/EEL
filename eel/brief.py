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
    """可选项 + **判别所需的元信息**。

    只给一行描述是不够的：实测模型在信息不足时会退化成"选第一个"，
    而且 100% 一致地选错。元信息不是装饰，是决策的原材料。
    """

    id: str
    description: str
    expected: str = ""          # 提案者自报的预期（只作参考，不作为裁决依据）

    # ---- 元信息（都可缺省；缺省时不渲染，保持向后兼容）----
    assets: list[str] = field(default_factory=list)   # 这一项会触及哪些资产
    steps_before: int | None = None
    steps_after: int | None = None
    delta_area: float | None = None        # 预期面积变化（负数=省）
    delta_quality: float | None = None     # 预期质量变化（负数=退步）
    reversible: bool | None = None         # 能不能撤回
    risk: str = ""                         # 已知风险（自由文本，短）
    provenance: str = ""                   # 出处：why.claim + 证据条数
    trials: int = 0                        # 这一项试过几次
    outcome: str = ""                      # 上次尝试的结果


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

    def to_text(self, rich: bool = True, limit: int | None = None) -> str:
        """给 Agent 读的形态。

        `rich=True` 渲染每个选项的元信息（默认）——那是决策的原材料；
        `rich=False` 是旧的极简形态，保留下来做对照实验。

        默认**不截断**任何条目。`limit` 只能用来控制体积，且被截断时会显式
        写出"另有 N 条未显示"——截断可以发生，但不许无声发生。
        """
        lines = [
            f"任务：{self.task}",
            f"与基准的一致度：{self.quality:.2f}",
            f"成本：均面积 {self.area:.1f}，{self.steps} 步",
            f"路线：{' -> '.join(self.route) or '（空）'}",
        ]
        def show(title: str, items: list[str]) -> None:
            """渲染一组条目。截断只发生在显式 limit 下，且必须自报。"""
            if not items:
                return
            lines.append(f"{title}：")
            shown = items if limit is None else items[:limit]
            lines.extend(f"  - {item}" for item in shown)
            if limit is not None and len(items) > limit:
                lines.append(f"  （另有 {len(items) - limit} 条未显示）")

        if self.golden_gaps:
            show("与基准的差异", self.golden_gaps)
        else:
            lines.append("与基准的差异：无（可交付）")
        show("成本热点", [f"{h['asset']} 占 {h['share']:.0%}" for h in self.hotspots])
        show("最近被拒", [f"{r['id']}：{r['why']}" for r in self.recent_rejects])
        if self.options:
            lines.append("可选项：")
            for o in self.options:
                suffix = f"（预期：{o.expected}）" if o.expected else ""
                lines.append(f"  - {o.id}：{o.description}{suffix}")
                if rich:
                    lines += _option_meta(o)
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


def hotspots(area_by_asset: dict[str, int], top: int | None = None) -> list[dict[str, Any]]:
    """按面积占比排序。

    **默认不截断。** 截到前 3 个是"前序处理"——它会悄悄改变事实：
    第 4 个资产可能才是某条选项真正触及的那个。要控制体积请用渲染端的
    显式 `limit`，它会把"省略了几条"写出来。
    """
    total = sum(area_by_asset.values()) or 1
    ranked = sorted(area_by_asset.items(), key=lambda kv: -kv[1])
    if top is not None:
        ranked = ranked[:top]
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


def _option_meta(o: Option) -> list[str]:
    """一条选项的元信息。只渲染**有值**的行，避免空字段变成噪音。"""
    out: list[str] = []
    if o.assets:
        out.append(f"      触及：{', '.join(o.assets)}")
    if o.steps_before is not None and o.steps_after is not None:
        out.append(f"      步数：{o.steps_before} → {o.steps_after}")
    bits: list[str] = []
    if o.delta_area is not None:
        bits.append(f"Δ面积 {o.delta_area:+.0f}")
    if o.delta_quality is not None:
        bits.append(f"Δ质量 {o.delta_quality:+.2f}")
    if o.reversible is not None:
        bits.append("可逆" if o.reversible else "**不可逆**")
    if bits:
        out.append("      预期：" + "，".join(bits))
    if o.provenance:
        out.append(f"      出处：{o.provenance}")
    if o.trials or o.outcome:
        tried = f"试过 {o.trials} 次" if o.trials else ""
        out.append("      历史：" + "；".join(x for x in (tried, o.outcome) if x))
    if o.risk:
        out.append(f"      风险：{o.risk}")
    return out
