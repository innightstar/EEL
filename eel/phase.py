"""优化循环的阶段状态机：什么时候靠变异、什么时候靠主动优化、什么时候该换模型。

四段，转移条件全部可测量：

```
        样本不足                     有可定点提案
   ┌──────────────┐            ┌──────────────┐
   │   explore    │───────────▶│   converge   │
   │ 靠变异收样本  │            │ 靠主动优化收敛 │
   └──────────────┘            └──────────────┘
          ▲                            │
          │        提案跑完且样本够了    │
          └────────────────────────────┘
                       │ 连续 stall_rounds 次变异无增益
                       ▼
              ┌──────────────────┐
              │    bottleneck    │──▶ 能力瓶颈：换模型 / 加工具
              └──────────────────┘──▶ 搜索瓶颈：加预算 / 人工
```

**这里最容易出的错是把两种瓶颈混成一个。** "变异 20 次都没赢"有两种完全不同的
原因，处置方式相反：

| 迹象 | 判定 | 该做什么 |
|---|---|---|
| 候选**在 Q 上就失败**（postcondition_failed） | **能力瓶颈**：当前工具集做不到 | 换模型、加工具。加搜索预算没用——空间里根本没有解 |
| 候选 Q 全过，但**成本没降** | **搜索瓶颈**：已在局部最优 | 加搜索预算、换变异算子、人工看结构 |

用同一句"达到模型瓶颈"盖过去，会导致在能力不足时不停地烧预算搜，或者在只是
搜不到时误换模型。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import AssetSet
from .optimize import analyze
from .trace import TraceRecord

# 阶段
EXPLORE = "explore"                    # 靠变异收集样本
CONVERGE = "converge"                  # 靠主动优化收敛
BOTTLENECK = "bottleneck"              # 变异已无增益

# 瓶颈类型
CAPABILITY = "capability"              # 工具/模型做不到
SEARCH = "search"                      # 空间里没搜到
NO_REDUNDANCY = "no_redundancy"        # 路线没有冗余可删（破坏性变异全失败）

# 下一步该谁干
DIRECTED = "directed"
MUTATION = "mutation"
MODEL = "model"
HUMAN = "human"


@dataclass
class MutationAttempt:
    """一次变异尝试的结果。`postcondition_failed` 是区分两种瓶颈的关键。"""

    candidate: str
    gain_area: float = 0.0        # 现任面积 - 候选面积，正数表示更省
    gain_success: float = 0.0     # 成功率提升
    postcondition_failed: bool = False
    trials: int = 0
    # 这个变异是否**意图保持 Q**。盲删一条必需步骤必然破坏 Q，那说明"没有冗余"，
    # 不说明"模型做不到"。不区分的话，一串盲删会全部被判成能力瓶颈。
    intent_preserves_q: bool = True

    @property
    def useful(self) -> bool:
        """有增益**且**没破坏 Q 才算赢。

        只比面积会得出荒谬结论：删掉验收那一步总能省面积，但它让路线自证不了，
        这种"赢"必须被排除，否则状态机永远到不了瓶颈。
        """
        return not self.postcondition_failed and (self.gain_area > 0 or self.gain_success > 0)

    def describe(self) -> str:
        kind = "Q 失败" if self.postcondition_failed else f"增益 {self.gain_area:+.0f} 面积"
        return f"{self.candidate}:{kind}"


@dataclass
class PhaseVerdict:
    phase: str
    actor: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)
    bottleneck_kind: str = ""

    def describe(self) -> str:
        kind = f"（{self.bottleneck_kind} 瓶颈）" if self.bottleneck_kind else ""
        return f"[{self.phase}{kind}] → {self.actor}: {self.reason}"


def _observation_counts(traces: Iterable[list[TraceRecord]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for records in traces:
        for rec in records:
            if rec.asset_id and rec.outcome != "skipped":
                counts[rec.asset_id] = counts.get(rec.asset_id, 0) + 1
    return counts


def assess(
    assets: AssetSet,
    traces: Iterable[list[TraceRecord]],
    attempts: Iterable[MutationAttempt] = (),
    *,
    min_observations: int = 3,
    stall_rounds: int = 5,
) -> PhaseVerdict:
    """判定当前阶段与该谁动手。

    判定顺序刻意如此：**先看结构证据能不能用**（主动优化），再决定要不要变异。
    反过来会拿统计证据去覆盖结构证据，那是倒退。
    """
    batches = [list(t) for t in traces if t]
    history = list(attempts)
    counts = _observation_counts(batches)
    proposals = analyze(assets, batches, min_observations=min_observations)

    # 样本是否够：每条被执行过的流，至少被观测到 min_observations 次
    thin = {a: n for a, n in counts.items() if n < min_observations}
    sample_ready = bool(counts) and not thin

    if proposals and sample_ready:
        return PhaseVerdict(
            phase=CONVERGE,
            actor=DIRECTED,
            reason=f"{len(proposals)} 条可定点改进的提案，且样本已够（每条流 ≥ "
                   f"{min_observations} 次观测）→ 先跑主动优化",
            evidence={"proposals": [p.asset_id for p in proposals],
                      "observations": counts},
        )

    if not sample_ready:
        return PhaseVerdict(
            phase=EXPLORE,
            actor=MUTATION,
            reason=(f"样本不足（{len(thin)} 条流观测 < {min_observations} 次）→ "
                    f"继续变异收集，此时任何统计判断都不可靠"),
            evidence={"thin": thin, "observations": counts,
                      "proposals": [p.asset_id for p in proposals]},
        )

    # 样本够、但结构上找不到可改的地方 → 进入变异区
    recent = history[-stall_rounds:]
    if len(recent) < stall_rounds:
        return PhaseVerdict(
            phase=EXPLORE,
            actor=MUTATION,
            reason=(f"无可定点提案（结构上已无浪费）→ 变异探索；"
                    f"已尝试 {len(recent)}/{stall_rounds} 次，尚未到判定点"),
            evidence={"attempts": len(history), "recent": len(recent)},
        )

    winners = [a for a in recent if a.useful]
    if winners:
        return PhaseVerdict(
            phase=EXPLORE,
            actor=MUTATION,
            reason=(f"最近 {stall_rounds} 次变异里有 {len(winners)} 次拿到增益 "
                    f"→ 还没到瓶颈，继续变异"),
            evidence={"winners": [a.candidate for a in winners]},
        )

    # 连续 stall_rounds 次无增益：区分瓶颈类型
    q_failures = sum(1 for a in recent if a.postcondition_failed)
    meaningful = [a for a in recent if a.intent_preserves_q]
    meaningful_fail = sum(1 for a in meaningful if a.postcondition_failed)
    evidence = {
        "tried": len(history),
        "last_rounds": [a.describe() for a in recent],
        "q_failures": q_failures,
        "q_preserving_attempts": len(meaningful),
        "q_preserving_failures": meaningful_fail,
        "best_gain_area": max((a.gain_area for a in recent), default=0.0),
    }

    if meaningful and meaningful_fail * 2 >= len(meaningful):
        kind = CAPABILITY
        reason = (f"最近 {stall_rounds} 次里，{meaningful_fail}/{len(meaningful)} 次"
                  f"**意图保持 Q** 的变异仍然在 Q 上失败 → 当前工具集做不到，"
                  f"加搜索预算无用，该换模型或加工具")
        actor = MODEL
    elif q_failures == len(recent) and not meaningful:
        # 破坏性变异全部失败：这不是能力问题，是**这条路线没有冗余**
        kind = NO_REDUNDANCY
        reason = (f"最近 {stall_rounds} 次全是破坏性变异（盲删），且全部让路线不自足 "
                  f"→ 路线没有冗余可删。该换变异算子（合并步骤 / 换工具 / 收窄边界），"
                  f"不是换模型")
        actor = HUMAN
    else:
        kind = SEARCH
        reason = (f"最近 {stall_rounds} 次变异的 Q 都过了，但成本没有下降 → "
                  f"已在局部最优，该换变异算子或人工看结构")
        actor = HUMAN
    return PhaseVerdict(phase=BOTTLENECK, actor=actor, reason=reason,
                        evidence=evidence, bottleneck_kind=kind)
