"""候选入口：接受**外部**产生的变异，并裁决它配不配进资产库。

这里定死一件事：**EEL 不发明变异。**

变异的来源只有两个：

- **模型自主发散**：LLM 看 trace、看失败、看现有资产，提出"这里该加一步 / 该换序 /
  该换个工具"。
- **人工介入**：人根据领域知识直接写一条候选。

框架的职责不是生成它们，而是四件事：

1. **接收**——任何来源都能提交，但必须带 `author` 与 `rationale`；
2. **校验**——结构上站不站得住（引用是否悬空、新流有没有 why、断言能否解析）；
3. **裁决**——配对比较 + 独立验收，**质量优先，成本其次**（字典序，不许拿质量换省）；
4. **留痕**——谁提的、为什么、改了什么、测出来多少，全进记录。

这样"加法变异"就不需要框架自己会写代码：模型或人提出"加一条数据校验流"，
入口校验它、裁决它、接受或拒绝它。框架缺的从来不是创意，是**仲裁**。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import assertlang

from .model import Asset, AssetKind, AssetSet, Precondition
from .runner import RunResult

MODEL = "model"
HUMAN = "human"

# 裁决结论
ACCEPT = "accept"
REJECT = "reject"


@dataclass
class Proposal:
    """一条外部候选。`assets` 是**提议之后**的完整资产集（便于模型整体改写）。"""

    id: str
    author: str            # model / human
    kind: str              # add_flow / drop_flow / merge_flows / narrow_entry / ...
    rationale: str         # 为什么它应当更好（可证伪的说法）
    assets: AssetSet
    evidence: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.author not in (MODEL, HUMAN):
            raise ValueError(f"未知来源 {self.author!r}，只接受 {MODEL} / {HUMAN}")
        if not self.rationale.strip():
            raise ValueError("候选必须给出理由——没有说法的改动无法被证伪")


@dataclass
class Adjudication:
    proposal_id: str
    verdict: str
    reasons: list[str] = field(default_factory=list)
    quality: tuple[float, float] = (0.0, 0.0)   # (现任, 候选)
    area: tuple[float, float] = (0.0, 0.0)
    author: str = ""
    kind: str = ""

    def describe(self) -> str:
        head = f"[{self.verdict}] {self.proposal_id}（{self.author}/{self.kind}）"
        body = (f"质量 {self.quality[0]:.2f}→{self.quality[1]:.2f}  "
                f"面积 {self.area[0]:.1f}→{self.area[1]:.1f}")
        return head + "  " + body + ("" if not self.reasons else "  ； " + "； ".join(self.reasons))


# --------------------------------------------------------------------------
# 结构校验：先确认它站得住，再谈它好不好
# --------------------------------------------------------------------------


def diff_ids(incumbent: AssetSet, proposed: AssetSet) -> tuple[set[str], set[str], set[str]]:
    before, after = set(incumbent.assets), set(proposed.assets)
    return after - before, before - after, {
        i for i in before & after
        if incumbent.assets[i].to_dict() != proposed.assets[i].to_dict()
    }


def validate_proposal(incumbent: AssetSet, proposal: Proposal) -> list[str]:
    """返回问题清单（空 = 结构上可以进入裁决）。"""
    problems: list[str] = []
    added, removed, changed = diff_ids(incumbent, proposal.assets)

    if not (added or removed or changed):
        problems.append("候选与现任完全相同，没有任何改动")

    # 1. 新流必须带可证伪的说法：没有 why 的步骤无法被判"该不该留"
    for aid in sorted(added | changed):
        asset = proposal.assets.assets[aid]
        if asset.kind is AssetKind.FLOW and not (asset.why and asset.why.claim.strip()):
            problems.append(f"{aid}: 新流缺少 why.claim，无法证伪")

    # 2. 断言与入口必须能解析
    for aid in sorted(added | changed):
        asset = proposal.assets.assets[aid]
        if asset.expects:
            try:
                assertlang.parse(asset.expects)
            except assertlang.AssertionSyntaxError as exc:
                problems.append(f"{aid}: expects 无法解析（{exc}）")
        if asset.entry and not asset.entry.is_empty():
            try:
                assertlang.parse({"all": list(asset.entry.all_of),
                                  "any": list(asset.entry.any_of)})
            except assertlang.AssertionSyntaxError as exc:
                problems.append(f"{aid}: entry 无法解析（{exc}）")

    # 3. 路线不能引用不存在的子流（悬空 = 运行期才炸）
    for aid in sorted(added | changed):
        asset = proposal.assets.assets[aid]
        for child in asset.children:
            if child not in proposal.assets.assets:
                problems.append(f"{aid}: 子流 {child!r} 不存在")

    # 4. 数据流顺序：某个句柄若有人写，写的人必须在读它之前
    #
    # 这条拦的是"顺序提错了"——模型完全可能提出"先聚合再 join"这种候选。
    # 不检查的话，运行期才在工具里 KeyError，看起来像框架坏了。
    for aid in sorted(added | changed):
        asset = proposal.assets.assets[aid]
        if asset.kind is not AssetKind.ROUTE:
            continue
        writers: dict[str, list[int]] = {}
        for idx, child in enumerate(asset.children):
            flow = proposal.assets.assets.get(child)
            if flow is None:
                continue
            for handle in flow.writes:
                writers.setdefault(handle, []).append(idx)
        for idx, child in enumerate(asset.children):
            flow = proposal.assets.assets.get(child)
            if flow is None:
                continue
            for handle in flow.reads:
                spots = writers.get(handle)
                if spots and min(spots) > idx:
                    problems.append(
                        f"{asset.id}: {child} 读 {handle!r}，但产出它的流在更后面")

    # 5. 不许删掉仍被别人引用的资产
    referenced: set[str] = set()
    for asset in proposal.assets.assets.values():
        referenced.update(asset.children)
    for aid in sorted(removed):
        if aid in referenced:
            problems.append(f"{aid}: 仍被其他资产引用，不能删除")

    return problems


# --------------------------------------------------------------------------
# 裁决：质量优先，成本其次（字典序，不许拿质量换省）
# --------------------------------------------------------------------------

RunFn = Callable[[AssetSet, dict[str, Any], int], RunResult]
VerifyFn = Callable[[dict[str, Any]], tuple[bool, str]]
PrepareFn = Callable[[dict[str, Any]], dict[str, Any]] | None


def _measure(
    assets: AssetSet,
    tasks: Iterable[dict[str, Any]],
    run: RunFn,
    verify: VerifyFn,
    prepare: PrepareFn,
    repeats: int,
) -> tuple[float, float]:
    """回传 (质量, 平均面积)。

    `verify` 可以回 bool，也可以回 [0,1] 的**分档得分**。分档很重要：
    像"四个 sheet 缺一个就算失败"这种全有全无的验收，会让"补对了三步"看起来
    和"什么都没做"一样，进化就永远迈不出第一步。
    """
    task_list = list(tasks)
    score_total = 0.0
    area_total = 0.0
    n = 0
    for task in task_list:
        for i in range(max(1, repeats)):
            t = prepare(task) if prepare is not None else task
            res = run(assets, t, i)
            ok, _ = verify(t)
            if isinstance(ok, bool):
                score = 1.0 if ok else 0.0
            else:
                score = max(0.0, min(1.0, float(ok)))
            score_total += score
            area_total += res.area
            n += 1
    return (score_total / n if n else 0.0), (area_total / n if n else 0.0)


def adjudicate(
    incumbent: AssetSet,
    proposal: Proposal,
    tasks: Iterable[dict[str, Any]],
    run: RunFn,
    verify: VerifyFn,
    prepare: PrepareFn = None,
    repeats: int = 1,
) -> Adjudication:
    """配对裁决。**质量先于成本**：质量降了直接拒，哪怕省很多。"""
    outcome = Adjudication(proposal_id=proposal.id, verdict=REJECT,
                           author=proposal.author, kind=proposal.kind)
    problems = validate_proposal(incumbent, proposal)
    if problems:
        outcome.reasons = problems
        return outcome

    q_now, a_now = _measure(incumbent, tasks, run, verify, prepare, repeats)
    q_new, a_new = _measure(proposal.assets, tasks, run, verify, prepare, repeats)
    outcome.quality = (q_now, q_new)
    outcome.area = (a_now, a_new)

    if q_new < q_now - 1e-9:
        outcome.reasons = [f"质量下降 {q_now:.2f}→{q_new:.2f}（质量优先于成本）"]
        return outcome
    if q_new > q_now + 1e-9:
        outcome.verdict = ACCEPT
        outcome.reasons = [f"质量提升 {q_now:.2f}→{q_new:.2f}"]
        return outcome
    if q_now <= 1e-9:
        # 两边都没做成任何事。这时比面积毫无意义——失败运行的面积只反映
        # 探索跑了多少步，不反映方案好坏。（evalkit 里也踩过同一个坑。）
        outcome.reasons = ["两边质量都是 0，面积无可比性"]
        return outcome
    if a_new < a_now - 1e-9:
        outcome.verdict = ACCEPT
        outcome.reasons = [f"质量持平，面积下降 {a_now:.1f}→{a_new:.1f}"]
        return outcome
    outcome.reasons = ["质量与面积都不优于现任"]
    return outcome


def record(adjudication: Adjudication, path: Path | str) -> Path:
    """把裁决写进账本。谁提的、测出多少，必须可回溯。"""
    import json
    from datetime import datetime, timezone

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "proposal": adjudication.proposal_id,
        "author": adjudication.author,
        "kind": adjudication.kind,
        "verdict": adjudication.verdict,
        "quality": list(adjudication.quality),
        "area": list(adjudication.area),
        "reasons": list(adjudication.reasons),
    }
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return p
