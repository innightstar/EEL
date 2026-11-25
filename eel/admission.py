"""准入闸门：新候选能不能进热路径。

规则是字典序的延续：**质量不得下降**是硬约束，**成本更低**才是收益。

判定用配对序贯检验（SPRT），而不是固定阈值比大小。原因是样本预算不对称：
旧资产有 N 次证据，新候选只有几次。固定阈值会犯 winner's curse——选中的那个
往往只是运气好，之后回归均值。序贯检验的价值是**能提前说不**：一旦证据足够
证明它不会更好，就停，不浪费试验预算。

另一个必须守的纪律：**试验预算用完仍无差异 → 拒绝**。默认不进热路径，
因为准入的错误代价（错误接受的资产长期收税）远大于拒绝的代价（少一条路线）。
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Iterable

from .model import Asset, AssetSet
from .runner import RunResult, Runner


ACCEPT = "accept"
REJECT = "reject"
CONTINUE = "continue"


@dataclass
class PairOutcome:
    task_id: str
    quality_delta: float   # +1 = 候选更好
    step_delta: float      # base - candidate，正数 = 候选更省步


@dataclass
class Admission:
    action: str
    pairs: int
    wins: int
    losses: int
    tied: int
    llr: float
    reason: str

    def describe(self) -> str:
        return (
            f"{self.action}: 胜 {self.wins} / 负 {self.losses} / 平 {self.tied}，"
            f"LLR={self.llr:+.2f}，{self.reason}"
        )


def replace_asset(assets: AssetSet, replacement: Asset) -> AssetSet:
    """生成一个把某条资产换成候选版本的副本（不动原对象）。"""
    clone = copy.deepcopy(assets)
    clone.assets[replacement.id] = replacement
    if replacement.kind.value == "route" and replacement.id not in clone.roots:
        clone.roots.append(replacement.id)
    return clone


def paired_outcomes(
    base_runner: Runner,
    cand_runner: Runner,
    tasks: Iterable[dict],
    repeats: int = 1,
    step_effect: float = 0.5,
) -> list[PairOutcome]:
    """同任务、同 seed，只换资产版本。"""
    out: list[PairOutcome] = []
    for i, task in enumerate(tasks):
        for r in range(repeats):
            seed = i * 100 + r
            base: RunResult = base_runner.run(task, seed=seed)
            cand: RunResult = cand_runner.run(task, seed=seed)
            out.append(
                PairOutcome(
                    task_id=task["id"],
                    quality_delta=(1.0 if cand.success else 0.0) - (1.0 if base.success else 0.0),
                    step_delta=float(base.steps - cand.steps),
                )
            )
    return out


def win_loss_tie(
    pairs: Iterable[PairOutcome], step_effect: float = 0.5
) -> tuple[int, int, int]:
    """把一个配对判成胜/负/平。

    先看质量；质量相同时才看成本，且成本差异必须超过 step_effect 才算数
    （否则是噪声/舍入，不是收益）。
    """
    wins = losses = tied = 0
    for p in pairs:
        if p.quality_delta > 0:
            wins += 1
        elif p.quality_delta < 0:
            losses += 1
        elif p.step_delta >= step_effect:
            wins += 1
        elif p.step_delta <= -step_effect:
            losses += 1
        else:
            tied += 1
    return wins, losses, tied


def spr_llr(wins: int, losses: int, p0: float = 0.5, p1: float = 0.65) -> float:
    """胜/负的序贯似然比（忽略平局：保守）。"""
    llr = 0.0
    if wins:
        llr += wins * math.log(p1 / p0)
    if losses:
        llr += losses * math.log((1.0 - p1) / (1.0 - p0))
    return llr


def admit(
    pairs: Iterable[PairOutcome],
    max_pairs: int,
    alpha: float = 0.05,
    beta: float = 0.20,
    p0: float = 0.5,
    p1: float = 0.65,
    step_effect: float = 0.5,
) -> Admission:
    """逐对累计，够了就停。"""
    upper = math.log((1.0 - beta) / alpha)
    lower = math.log(beta / (1.0 - alpha))
    wins = losses = tied = 0
    n = 0
    llr = 0.0
    for p in pairs:
        n += 1
        w, lo, t = win_loss_tie([p], step_effect)
        wins += w
        losses += lo
        tied += t
        llr = spr_llr(wins, losses, p0, p1)
        if llr >= upper:
            return Admission(ACCEPT, n, wins, losses, tied, llr,
                             f"质量不掉且更省（越过上界 {upper:.2f}）")
        if llr <= lower:
            return Admission(REJECT, n, wins, losses, tied, llr,
                             f"没有证据表明更好（越过下界 {lower:.2f}）")
        if n >= max_pairs:
            return Admission(REJECT, n, wins, losses, tied, llr,
                             f"试验预算用完仍无定论（{n}/{max_pairs}）→ 保守拒绝")
    return Admission(CONTINUE, n, wins, losses, tied, llr, "证据不足，需要更多配对试验")


def gate(
    base_runner: Runner,
    candidate: Asset,
    tasks: Iterable[dict],
    max_pairs: int = 20,
    repeats: int = 1,
    step_effect: float = 0.5,
) -> Admission:
    """完整闸门：替换资产 → 配对跑 → 序贯判定。"""
    cand_assets = replace_asset(base_runner.assets, candidate)
    cand_runner = Runner(
        cand_assets,
        base_runner.toolbox,
        agent=base_runner.agent,
        run_dir=base_runner.run_dir / "admission",
        model_version=base_runner.model_version,
        asset_set_commit=base_runner.asset_set_commit,
        evaluator_version=base_runner.evaluator_version,
    )
    pairs = paired_outcomes(base_runner, cand_runner, tasks, repeats, step_effect)
    return admit(pairs, max_pairs=max_pairs, step_effect=step_effect)
