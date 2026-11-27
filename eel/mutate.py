"""变异器：产出候选资产，**从不自动上线**。

只做两种变异，因为只有这两种能从现有证据里**无歧义地**推出来：

| 变异 | 依据 | 何时提 |
|---|---|---|
| `drop_flow` | 删掉一条流 | 优化器判定零效应时；或作为盲探索 |
| `reorder` | 交换相邻两步 | 两者之间**没有数据依赖**时才允许 |

**`narrow_entry` 现在做不了，这是有原因的。** 收窄入口条件需要知道"哪次执行里这条
流的输出真的被后续消费了"，也就是需要**每一步的状态快照**。而我们的 trace 记的是
`entry_basis` 与 `inputs_digest`（摘要），不是完整状态——摘要不能反推出条件。
所以这条变异被卡在"缺状态快照"上，不是没写。

安全规则（三条，缺一不可）：

1. 候选只在内存里，`apply` 返回新 AssetSet，原对象不动；
2. 每个候选必须过**配对比较**（同一批任务、同一 seed），不看单次结果；
3. Q 失败优先记为能力信号，不算"成本变差"——两者处置相反。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .admission import replace_asset
from .ablation import summarize
from .model import Asset, AssetKind, AssetSet
from .optimize import DROP_FLOW, analyze
from .phase import MutationAttempt
from .runner import RunResult
from .trace import TraceRecord

DROP = "drop_flow"
REORDER = "reorder"


@dataclass
class Candidate:
    kind: str
    route_id: str
    asset: Asset                      # 修改后的**路线副本**
    rationale: str
    evidence: dict[str, Any] = field(default_factory=dict)
    # 这个变异**是否意图保持 Q**。
    #
    # 盲删一条步骤是"破坏性"的：它本来就可能让路线站不住，那不算能力问题，
    # 只说明这条路线没有冗余。有结构证据支持的删除（零效应流）才是意图保持 Q 的。
    # 不作这个区分，一串盲删会全部被判成"能力瓶颈"，从而得出"该换模型"的错误结论。
    preserves_q: bool = True

    def describe(self) -> str:
        return f"[{self.kind}] {self.route_id}: {self.rationale}"


@dataclass
class Evaluation:
    candidate: Candidate
    attempt: MutationAttempt
    base: dict[str, float] = field(default_factory=dict)
    cand: dict[str, float] = field(default_factory=dict)
    applicable: bool = True     # 该路线的任务在基线里压根没触发 → 这个候选没有证据

    def describe(self) -> str:
        a = self.attempt
        if not self.applicable:
            return f"{self.candidate.describe()} → 未触发（该路线在这批任务里没被用到）"
        verdict = "Q 不自足" if a.postcondition_failed else f"Δ面积 {a.gain_area:+.0f}"
        return f"{self.candidate.describe()} → {verdict}"


def _route_of(assets: AssetSet, flow_id: str) -> Asset | None:
    for root in assets.roots:
        route = assets.assets.get(root)
        if route is None:
            continue
        if flow_id in _descendants(assets, root):
            return route
    return None


def _descendants(assets: AssetSet, root: str) -> set[str]:
    return {a.id for a in assets.traverse(root)}


def _copy_route(route: Asset, children: list[str]) -> Asset:
    clone = Asset.from_dict(route.to_dict())
    clone.children = list(children)
    return clone


# --------------------------------------------------------------------------
# 提案
# --------------------------------------------------------------------------


def propose(
    assets: AssetSet,
    traces: Iterable[list[TraceRecord]] = (),
    *,
    include_exploratory: bool = True,
    min_observations: int = 3,
) -> list[Candidate]:
    """产出候选。先吃结构提案，再（可选）加盲探索候选。"""
    batches = [list(t) for t in traces if t]
    out: list[Candidate] = []

    for proposal in analyze(assets, batches, min_observations=min_observations):
        if proposal.action != DROP_FLOW:
            continue  # 其余动作目前没有可无歧义落地的形式
        route = _route_of(assets, proposal.asset_id)
        if route is None or proposal.asset_id not in route.children:
            continue
        out.append(Candidate(
            kind=DROP, route_id=route.id,
            asset=_copy_route(route, [c for c in route.children if c != proposal.asset_id]),
            rationale=f"删掉 {proposal.asset_id}（{proposal.reason}）",
            evidence={"proposal": proposal.to_dict()},
            preserves_q=True,
        ))

    if not include_exploratory:
        return out

    seen = {c.describe() for c in out}
    for route_id in assets.roots:
        route = assets.assets.get(route_id)
        if route is None or route.kind is not AssetKind.ROUTE:
            continue
        # 盲删：每条流都试一次
        for child in route.children:
            cand = Candidate(
                kind=DROP, route_id=route_id,
                asset=_copy_route(route, [c for c in route.children if c != child]),
                rationale=f"盲探索：删掉 {child}",
                evidence={"exploratory": True},
                preserves_q=False,   # 盲删是破坏性的：可能让路线站不住
            )
            if cand.describe() not in seen:
                seen.add(cand.describe())
                out.append(cand)
        # 相邻交换：只在没有数据依赖时允许
        for i in range(len(route.children) - 1):
            a, b = route.children[i], route.children[i + 1]
            fa, fb = assets.assets.get(a), assets.assets.get(b)
            if fa is None or fb is None:
                continue
            if set(fb.reads) & set(fa.writes):
                continue  # b 依赖 a 的输出，换了就断
            swapped = list(route.children)
            swapped[i], swapped[i + 1] = swapped[i + 1], swapped[i]
            cand = Candidate(
                kind=REORDER, route_id=route_id, asset=_copy_route(route, swapped),
                rationale=f"盲探索：交换 {a} 与 {b}（无数据依赖）",
                evidence={"exploratory": True},
                preserves_q=True,    # 无数据依赖的换序不该破坏 Q
            )
            if cand.describe() not in seen:
                seen.add(cand.describe())
                out.append(cand)
    return out


# --------------------------------------------------------------------------
# 应用与评估
# --------------------------------------------------------------------------


def apply(assets: AssetSet, candidate: Candidate) -> AssetSet:
    """返回带候选的新 AssetSet；原对象不动。"""
    return replace_asset(assets, candidate.asset)


RunFn = Callable[[AssetSet, dict[str, Any], int], RunResult]


def evaluate(
    assets: AssetSet,
    candidate: Candidate,
    tasks: Iterable[dict[str, Any]],
    run: RunFn,
    repeats: int = 1,
) -> Evaluation:
    """配对比较：同一批任务、同一批 seed，只换资产。"""
    task_list = list(tasks)
    base_results: list[RunResult] = []
    cand_results: list[RunResult] = []
    mutated = apply(assets, candidate)

    for task in task_list:
        for i in range(max(1, repeats)):
            base_results.append(run(assets, task, i))
            cand_results.append(run(mutated, task, i))

    base = summarize(base_results)
    cand = summarize(cand_results)

    # 该路线的任务在这批任务里是否真的被触发过。没触发就没有证据——
    # 否则"改了一条从不执行的路线"会得到 Δ=0，被当成"无增益"，污染瓶颈判定。
    applicable = any(
        candidate.route_id in (r.used_assets or []) for r in base_results
    )

    # "Q 不自足"必须是**相对基线**的：基线自己就可能带探索步（例如 task 只要一步
    # 就结束、路线不认领），那种情况下候选没多探索，不该算它的问题。
    needs_exploration = any(
        (c.explore_steps or 0) > (b.explore_steps or 0)
        for b, c in zip(base_results, cand_results)
    )
    lost_success = any((not c.success) and b.success
                       for b, c in zip(base_results, cand_results))
    attempt = MutationAttempt(
        candidate=f"{candidate.kind}@{candidate.route_id}",
        gain_area=base.mean_area - cand.mean_area,
        gain_success=base.success_rate - cand.success_rate,
        postcondition_failed=needs_exploration or lost_success,
        intent_preserves_q=candidate.preserves_q,
        trials=len(task_list) * max(1, repeats) if applicable else 0,
    )
    return Evaluation(
        candidate=candidate,
        attempt=attempt,
        base={"area": base.mean_area, "success": base.success_rate,
              "steps": base.mean_steps},
        cand={"area": cand.mean_area, "success": cand.success_rate,
              "steps": cand.mean_steps},
        applicable=applicable,
    )


def evaluate_all(
    assets: AssetSet,
    candidates: Iterable[Candidate],
    tasks: Iterable[dict[str, Any]],
    run: RunFn,
    repeats: int = 1,
    *,
    only_applicable: bool = True,
) -> list[Evaluation]:
    """逐个评估。默认丢掉"没触发"的候选——它们没有证据，不该进瓶颈统计。"""
    out = [evaluate(assets, c, tasks, run, repeats) for c in candidates]
    return [e for e in out if e.applicable] if only_applicable else out
