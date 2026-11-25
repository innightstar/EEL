"""特化：工厂的出厂步骤。

一条路线什么时候可以冻成专职 Agent？这是整套经济结构的枢纽——过早特化会
把"探索在偷偷兜底"的部分一起冻掉，之后失败而且没有 trace 可查。

五个信号，全部能从 trace 与账本算出：

| 信号 | 含义 | 作用 |
|---|---|---|
| **exploration_ratio** | 探索步 / 总步数 | **硬门槛**：占比高说明路线之外还在兜底 |
| deviation_rate | 偏离任务数 / 命中任务数 | 边界不稳必然误进 |
| validated_instances | 独立任务实例数 | 单实例"验证过"是噪声 |
| hits | 命中次数 | 从未命中谈不上成熟 |
| area_per_step | 面积 / 步数 | 顺带暴露"上下文是不是已经在膨胀" |

`ready` 是硬判定，不是打分：宁可晚特化，不可早特化——前者只是继续付训练期成本，
后者会把未收敛的流程冻结成"看起来确定"的东西。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .manifest import AgentSetManifest, compile_agentset
from .model import AssetSet
from .runner import RunResult


# 默认门槛。宁可保守：特化是单向门，回滚要重新走一遍工厂。
MAX_EXPLORATION = 0.15
MAX_DEVIATION = 0.05
MIN_INSTANCES = 3


@dataclass
class Readiness:
    route_id: str
    task_class: str
    hits: int = 0
    tasks: int = 0
    exploration_ratio: float = 1.0
    deviation_rate: float = 1.0
    validated_instances: int = 0
    validated_task_ids: list[str] = field(default_factory=list)
    area_per_step: float = 0.0
    ready: bool = False
    blockers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "route_id": self.route_id,
            "task_class": self.task_class,
            "hits": self.hits,
            "exploration_ratio": round(self.exploration_ratio, 4),
            "deviation_rate": round(self.deviation_rate, 4),
            "validated_instances": self.validated_instances,
            "area_per_step": round(self.area_per_step, 2),
            "ready": self.ready,
            "blockers": list(self.blockers),
        }

    def describe(self) -> str:
        state = "READY" if self.ready else "blocked"
        tail = "" if self.ready else "  ← " + "；".join(self.blockers)
        return (
            f"{self.route_id:28s} {state:8s} "
            f"探索占比={self.exploration_ratio:.0%} 偏离率={self.deviation_rate:.0%} "
            f"实例={self.validated_instances} 面积/步={self.area_per_step:.0f}{tail}"
        )


def readiness(
    assets: AssetSet,
    route_id: str,
    results: Iterable[RunResult],
    task_class: str | None = None,
    max_exploration: float = MAX_EXPLORATION,
    max_deviation: float = MAX_DEVIATION,
    min_instances: int = MIN_INSTANCES,
) -> Readiness:
    runs = list(results)
    hits = [r for r in runs if r.route == route_id]
    cls = task_class or assets[route_id].origin.get("task_class", "unknown")

    total_steps = sum(r.steps for r in hits)
    explore_steps = sum(r.explore_steps for r in hits)
    exploration = explore_steps / total_steps if total_steps else 1.0
    deviation = (sum(1 for r in hits if r.deviation) / len(hits)) if hits else 1.0
    instances = len({r.task_id for r in hits if route_id in r.validated})
    task_ids = sorted({r.task_id for r in hits if route_id in r.validated})
    area_per_step = (sum(r.area for r in hits) / total_steps) if total_steps else 0.0

    blockers: list[str] = []
    if not hits:
        # 从未命中时，其余信号都是"无数据"，不该一起报——否则 100% 的噪声
        # 会盖掉真正的信息：这条路线根本没被用过。
        return Readiness(
            route_id=route_id,
            task_class=cls,
            ready=False,
            blockers=["从未命中该路线"],
        )
    if exploration > max_exploration:
        blockers.append(f"探索占比 {exploration:.0%} > {max_exploration:.0%}（路线之外还在兜底）")
    if deviation > max_deviation:
        blockers.append(f"偏离率 {deviation:.0%} > {max_deviation:.0%}")
    if instances < min_instances:
        blockers.append(f"只验证了 {instances} 个实例 < {min_instances}")

    return Readiness(
        route_id=route_id,
        task_class=cls,
        hits=len(hits),
        tasks=len({r.task_id for r in hits}),
        exploration_ratio=exploration,
        deviation_rate=deviation,
        validated_instances=instances,
        validated_task_ids=task_ids,
        area_per_step=area_per_step,
        ready=not blockers,
        blockers=blockers,
    )


def plan(
    assets: AssetSet,
    results: Iterable[RunResult],
    route_ids: Iterable[str] | None = None,
    **kwargs: object,
) -> list[Readiness]:
    """给所有路线出一份就绪度报告，按"离就绪最近"排序。

    排序用探索占比——它是最有信息量的那一个：别的信号都可能被少量样本放大，
    而探索占比只要还高，就说明这条路线没真正覆盖住这类任务。
    """
    runs = list(results)
    ids = list(route_ids) if route_ids is not None else [
        a.id for a in assets if a.kind.value == "route"
    ]
    reports = [readiness(assets, rid, runs, **kwargs) for rid in ids if rid in assets]
    return sorted(reports, key=lambda r: (not r.ready, r.exploration_ratio, r.route_id))


def compile_ready(
    assets: AssetSet,
    reports: Iterable[Readiness],
    set_id: str,
    factory_commit: str = "dev",
) -> AgentSetManifest:
    """把 Ready 的路线编译成 AgentSet。

    回归集直接取报告里记下的**验证过的任务实例**——报告已经算过一次，
    不再让调用方重算（那会让"就绪"和"回归集"来自两批不同的数据）。
    """
    specs: list[dict[str, object]] = []
    for rep in reports:
        if not rep.ready:
            continue
        specs.append({
            "agent_id": f"agent.{rep.task_class}",
            "route_id": rep.route_id,
            "task_class": rep.task_class,
            "regression": list(rep.validated_task_ids),
        })
    return compile_agentset(assets, specs, set_id=set_id, factory_commit=factory_commit)


def report_text(reports: Iterable[Readiness]) -> str:
    return "\n".join(r.describe() for r in reports)
