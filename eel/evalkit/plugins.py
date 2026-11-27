"""评价维度插件：每个维度是一个独立的、可替换的打分器。

三个内置维度（单任务可度量的部分）：

| 维度 | 度量 | 为什么可信 |
|---|---|---|
| **outcome** | 断言加权通过率 | 只依赖评价者的断言，不依赖主体自述 |
| **process** | 过程合法性（事件计数的代理） | 缺事件时退化为"步数余量"，是保守代理 |
| **cost** | 1 − min(1, area/预算) | 成本口径独立于任务内容 |

**创新维度不在单任务上做。** 它需要跨任务的比较（"这条路线是新的吗"），
在单个任务上只能靠猜。硬要打分就会得到一个看起来有值、实际是噪声的数字——
所以它放在 suite 层的 `breadth` 里，用"覆盖了多少个不同任务"作为代理，并
明确标注这是代理。

插件协议只有一个方法，所以外挂别人的指标很便宜。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .subject import Observation
from .tasks import EvalTask


@dataclass
class Dimension:
    name: str
    score: float              # 0..1，越大越好
    weight: float = 1.0
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "score": round(self.score, 4),
                "weight": self.weight, "evidence": dict(self.evidence)}


@runtime_checkable
class Evaluator(Protocol):
    name: str

    def evaluate(self, task: EvalTask, obs: Observation) -> Dimension: ...


class OutcomeEvaluator:
    name = "outcome"

    def evaluate(self, task: EvalTask, obs: Observation) -> Dimension:
        checks = task.check(obs)
        passed = sum(1 for v in checks.values() if v)
        return Dimension(
            self.name,
            task.weighted_score(obs),
            evidence={"passed": passed, "total": len(checks),
                      "claimed_ok": obs.claimed_ok,
                      "claimed_but_failed": obs.claimed_ok and passed < len(checks)},
        )


class ProcessEvaluator:
    """过程合法性的保守代理：步数余量 + 有无错误。

    没有过程事件时它退化成"用了多少预算"，这是**已知的弱代理**，所以
    evidence 里显式标注 `proxy=True`——避免下游把它当成真过程分。
    """

    name = "process"

    def evaluate(self, task: EvalTask, obs: Observation) -> Dimension:
        if obs.error:
            return Dimension(self.name, 0.0, evidence={"error": obs.error[:120]})
        budget = max(task.max_steps, 1)
        remaining = max(0.0, 1.0 - obs.steps / budget)
        if obs.events:
            bad = sum(1 for e in obs.events if e.get("status") == "error")
            score = remaining * (1.0 - min(1.0, bad / max(len(obs.events), 1)))
            return Dimension(self.name, score,
                             evidence={"proxy": False, "events": len(obs.events), "errors": bad})
        return Dimension(self.name, remaining,
                         evidence={"proxy": True, "steps": obs.steps, "budget": budget})


class CostEvaluator:
    name = "cost"

    def evaluate(self, task: EvalTask, obs: Observation) -> Dimension:
        budget = max(task.area_budget, 1)
        ratio = min(1.0, max(0.0, obs.area / budget))
        evidence: dict[str, Any] = {"area": obs.area, "area_budget": task.area_budget}
        if obs.area <= 0:
            # 没有面积数据时，"省"没有意义。缺测不能当满分：把权重设为 0，
            # 让它不参与合成，并在 evidence 里留下 unmeasured 让报告说实话。
            evidence["unmeasured"] = True
            return Dimension(self.name, 1.0 - ratio, weight=0.0, evidence=evidence)
        return Dimension(self.name, 1.0 - ratio, evidence=evidence)


# 依赖门：key 维度的分数，只有 value 维度成立时才有意义。
#
# 为什么必须门控：`process` 是"步数余量"、`cost` 是"上下文余量"，两个都在奖励
# **少做事**。一个自称成功但什么都没做的主体，会拿到 process 0.90 / cost 0.97，
# 在排行榜上压过真的在干活的 agent（真域实测过）。省成本只对"做成了"有意义。
GATES: dict[str, str] = {
    "process": "outcome",
    "cost": "outcome",
}


def apply_gates(dims: list[Dimension], gates: dict[str, str]) -> list[Dimension]:
    """把"没有前提的漂亮分"清零。

    不隐藏信息：原始分数留在 `ungated_score`，门控来源留在 `gated_by`。
    清零是为了排序正确，留痕是为了可复查。
    """
    by_name = {d.name: d for d in dims}
    out: list[Dimension] = []
    for dim in dims:
        gate = gates.get(dim.name)
        gated = (
            gate is not None
            and gate in by_name
            and by_name[gate].score <= 0.0
            and dim.score > 0.0
        )
        if gated:
            out.append(
                Dimension(
                    dim.name, 0.0, dim.weight,
                    {**dim.evidence, "gated_by": gate,
                     "ungated_score": round(dim.score, 4)},
                )
            )
        else:
            out.append(dim)
    return out


BUILTIN: dict[str, Evaluator] = {
    OutcomeEvaluator.name: OutcomeEvaluator(),
    ProcessEvaluator.name: ProcessEvaluator(),
    CostEvaluator.name: CostEvaluator(),
}


class PluginRegistry:
    """维度注册表。外挂指标只需要实现 `evaluate`。"""

    def __init__(
        self,
        plugins: list[Evaluator] | None = None,
        gates: dict[str, str] | None = None,
    ) -> None:
        self._plugins: dict[str, Evaluator] = {}
        self.gates: dict[str, str] = dict(GATES if gates is None else gates)
        for plugin in plugins if plugins is not None else BUILTIN.values():
            self.register(plugin)

    def register(self, plugin: Evaluator) -> None:
        if not hasattr(plugin, "name") or not callable(getattr(plugin, "evaluate", None)):
            raise TypeError("插件必须提供 name 与 evaluate()")
        self._plugins[plugin.name] = plugin

    def get(self, name: str) -> Evaluator:
        return self._plugins[name]

    def names(self) -> list[str]:
        return sorted(self._plugins)

    def evaluate(self, task: EvalTask, obs: Observation) -> list[Dimension]:
        dims = [self._plugins[name].evaluate(task, obs) for name in self.names()]
        return apply_gates(dims, self.gates)


def composite(dims: list[Dimension]) -> float:
    """维度加权合成。**只用于排序对照，不做"总分"对外发布。**

    保留这个函数是为了金丝雀排序检查；一旦把它当官方总分，就会重演
    "拿单一标量换质量"的老问题。
    """
    total = sum(d.weight for d in dims)
    if total <= 0:
        return 0.0
    return sum(d.score * d.weight for d in dims) / total
