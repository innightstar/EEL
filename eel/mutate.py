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
from .distill import distill_one
from .model import (
    Action,
    Asset,
    AssetKind,
    AssetSet,
    Durability,
    Precondition,
    Rationale,
)
from .optimize import DROP_FLOW, analyze
from .phase import MutationAttempt
from .runner import RunResult
from .tools import COMPOSE_TOOL
from .trace import TraceRecord

DROP = "drop_flow"
REORDER = "reorder"
MERGE = "merge_flows"


@dataclass
class MergePlan:
    """合并方案。**先抽象，再合并**——抽象失败就不许合并。

    为什么必须这样：合并省下的面积，本质是省掉了「两次动作之间那次判断」的过程
    信息。单次任务里用不上，泛用时却必须回来。所以合并的前提是**先把这个说法
    落进泛用知识层**；否则合并就是删知识，只是账面好看。
    """

    a_id: str
    b_id: str
    merged: Asset | None = None
    knowledge: list[Asset] = field(default_factory=list)
    refusal: str = ""
    inherited_invalid_when: list[str] = field(default_factory=list)
    moved_claims: list[str] = field(default_factory=list)
    durability: str = ""

    @property
    def ok(self) -> bool:
        return self.merged is not None

    def describe(self) -> str:
        if not self.ok:
            return f"拒绝合并 {self.a_id}+{self.b_id}：{self.refusal}"
        return (f"合并 {self.a_id}+{self.b_id} → {self.merged.id}；"
                f"说法先落到 {len(self.knowledge)} 条泛用知识；"
                f"继承 invalid_when {len(self.inherited_invalid_when)} 条")


def plan_merge(
    assets: AssetSet,
    a_id: str,
    b_id: str,
    validated_on: Iterable[str] = (),
) -> MergePlan:
    """产出一份合并方案：先为子流生成泛化知识，再合成主流元素。

    合并省的不是工具调用，是**它们之间那次决策**——以及那次决策要背的上下文。
    所以合流的指令里同时含两个动作，中间产出的句柄不再越过决策边界。

    只在 B 依赖 A 的输出时才值得合：不依赖的话两步本来就独立，合在一起只是让
    路线失去分支能力。
    """
    a = assets.assets.get(a_id)
    b = assets.assets.get(b_id)
    plan = MergePlan(a_id=a_id, b_id=b_id)

    if a is None or b is None:
        plan.refusal = "子流不存在"
        return plan
    if a.kind is not AssetKind.FLOW or b.kind is not AssetKind.FLOW:
        plan.refusal = "只能合并两条流"
        return plan
    if not (set(b.reads) & set(a.writes)):
        plan.refusal = "B 不依赖 A 的输出，合并会丢掉分支能力"
        return plan
    # —— 抽象前置：没有可证伪的说法，就抽不出泛化知识，合并等于删知识 ——
    missing = [x.id for x in (a, b) if not (x.why and x.why.claim.strip())]
    if missing:
        plan.refusal = f"子流缺少 why.claim（{missing}），抽象不出说法，不允许合并"
        return plan

    readings = list(validated_on)
    knowledge: list[Asset] = [distill_one(src, readings).knowledge for src in (a, b)]
    plan.knowledge = knowledge
    plan.moved_claims = [a.why.claim, b.why.claim]

    # 边界与耐久必须并过来：合并后的流同时承担两个前提，任一条失效都得让它失效
    inherited = list(dict.fromkeys(list(a.invalid_when) + list(b.invalid_when)))
    plan.inherited_invalid_when = inherited
    weaker = (Durability.MODEL_PATCH
              if Durability.MODEL_PATCH in (a.durability, b.durability)
              else Durability.INVARIANT)
    plan.durability = weaker.value

    reads = list(a.reads) + [h for h in b.reads if h not in a.writes and h not in a.reads]
    writes = list(a.writes) + [h for h in b.writes if h not in a.writes]
    expects: dict[str, Any] = {}
    for src in (a.expects, b.expects):
        if isinstance(src, dict):
            expects.update(src)

    plan.merged = Asset(
        id=f"flow.merged-{a_id.split('.')[-1]}-{b_id.split('.')[-1]}",
        kind=AssetKind.FLOW,
        why=Rationale(
            claim=(f"当 {a_id} 与 {b_id} 必然相邻且后者消费前者的输出时，"
                   f"并成一个决策点不损失信息（说法已落在泛用知识层）"),
            evidence=[f"data_dependency:{','.join(sorted(set(b.reads) & set(a.writes)))}"]
                     + [f"derived_from:{k.id}" for k in knowledge],
        ),
        action=Action(COMPOSE_TOOL, {"of": [
            {"tool": a.action.tool, "args": dict(a.action.args)},
            {"tool": b.action.tool, "args": dict(b.action.args)},
        ]}),
        reads=reads, writes=writes, expects=expects,
        entry=Precondition(all_of=list(a.entry.all_of), any_of=list(a.entry.any_of)),
        invalid_when=inherited,
        durability=weaker,
        origin={"source": "merged", "parents": [a_id, b_id]},
        notes=(f"由 {a_id} + {b_id} 合并而来（候选，未经准入）。"
               f"子流说法见 {[k.id for k in knowledge]}"),
    )
    return plan


def merge_pair(assets: AssetSet, a_id: str, b_id: str) -> Asset | None:
    """只要合并结果；抽象失败（缺 why / 无依赖）时返回 None。"""
    return plan_merge(assets, a_id, b_id).merged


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
    # 合并类变异需要往资产表里新增流，不是只改路线
    extra_assets: list[Asset] = field(default_factory=list)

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
        # 合并：相邻两步且 B 依赖 A 的输出时，合成一个决策点。
        # **先抽象再合并**：plan_merge 会先把两个子流的说法蒸馏成泛化知识，
        # 抽象不出来就拒绝合并（返回 None）。
        #
        # **最后一步不许合并掉**：它承担路线的验收（route.expects 通常就来自它）。
        # 合掉它之后，路线只剩一步，与"整体调用"没有区别——10 轮实验里这条曲线
        # 会一路压到 1 步，把分解买到的可定位性全部还回去。
        acceptance_step = route.children[-1] if route.children else None
        for i in range(len(route.children) - 1):
            a_id, b_id = route.children[i], route.children[i + 1]
            if acceptance_step in (a_id, b_id):
                continue
            plan = plan_merge(assets, a_id, b_id)
            if not plan.ok or plan.merged is None:
                continue
            merged = plan.merged
            new_children = list(route.children)
            new_children[i:i + 2] = [merged.id]
            cand = Candidate(
                kind=MERGE, route_id=route_id,
                asset=_copy_route(route, new_children),
                rationale=(f"合并 {a_id} + {b_id}（有数据依赖，可省一次决策；"
                           f"说法已落到 {len(plan.knowledge)} 条泛化知识）"),
                evidence={"merged": merged.id, "saves_steps": 1,
                          "knowledge": [k.id for k in plan.knowledge],
                          "inherited_invalid_when": plan.inherited_invalid_when},
                preserves_q=True,          # 两个动作都还在，Q 应当仍成立
                # 泛化知识必须随候选一起进资产表：面积省在常驻上下文上，
                # 信息挪到按需检索的泛用层——不带着走就是删知识。
                extra_assets=[merged, *plan.knowledge],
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
    mutated = replace_asset(assets, candidate.asset)
    for extra in candidate.extra_assets:
        mutated.assets[extra.id] = extra
    return mutated


RunFn = Callable[[AssetSet, dict[str, Any], int], RunResult]
PrepareFn = Callable[[dict[str, Any]], dict[str, Any]]


def evaluate(
    assets: AssetSet,
    candidate: Candidate,
    tasks: Iterable[dict[str, Any]],
    run: RunFn,
    repeats: int = 1,
    prepare: PrepareFn | None = None,
) -> Evaluation:
    """配对比较：同一批任务、同一批 seed，只换资产。

    `prepare` 是**环境重置钩子**，对真域不是可选项：第一次 run 会把仓库修好，
    第二次 run 就在"已经修好的世界"里再修一次，两边都会失败，于是 Δ 恒等于 0。
    这个问题在 `noise_floor` 里修过一次，这里又出现了一次——说明重置不该是
    "记得传的选项"，而该是实验框架的强制步骤（见 §不变量）。
    """
    task_list = list(tasks)
    base_results: list[RunResult] = []
    cand_results: list[RunResult] = []
    mutated = apply(assets, candidate)

    def fresh(task: dict[str, Any]) -> dict[str, Any]:
        return prepare(task) if prepare is not None else task

    for task in task_list:
        for i in range(max(1, repeats)):
            base_results.append(run(assets, fresh(task), i))
            cand_results.append(run(mutated, fresh(task), i))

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
    prepare: PrepareFn | None = None,
) -> list[Evaluation]:
    """逐个评估。默认丢掉"没触发"的候选——它们没有证据，不该进瓶颈统计。"""
    out = [evaluate(assets, c, tasks, run, repeats, prepare) for c in candidates]
    return [e for e in out if e.applicable] if only_applicable else out
