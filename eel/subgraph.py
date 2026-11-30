"""子图合并：让执行层只画自己那一段，最后拼成全局流元模型。

## 问题

执行层被临时拉起，做完一个子模块就销毁。它天然不产流元模型——产物有了，
"怎么做的"没了。结果是**训练学不到东西**：每次执行都是一次性劳动，
资产永远长不出来。

## 解法

每个执行层必须交回一份**自己的子图**（只画它那一段），监管层把子图合并。

只说"要交子图"不够，合并必须**能验证**，否则子图接不上、合出来是断的：

| 检查 | 不通过的后果 |
|---|---|
| 每条 `reads` 必须有生产者（本子图早先的写、上游子图的输出、或任务输入） | 合并出的路线会在中途断掉 |
| 同一句柄若被两个**不同**步骤写 → 冲突 | 后者会静默覆盖前者，"谁产出的"说不清 |
| 相同步骤（工具+读写+断言全同）→ 去重，不重复训练 | 复用率虚低、成本虚高 |
| 合并后必须无环 | 路线不可执行 |

## 为什么必须由监管层合并，而不是让某个执行层画全图

画全图的那个 agent 就必须知道所有子模块——**上下文又爆了**。
让每个执行层只知道自己那一段，是分层的全部意义。
监管层合并时手里是 N 份小图，不是 N 份执行细节。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import Action, Asset, AssetKind, AssetSet, Precondition, Rationale

# 任务自带的输入句柄，任何步骤都可以直接读，不需要生产者
EXTERNAL = {"workdir", "task", "state", "config"}


@dataclass
class Step:
    """子图里的一步。字段与资产模型对齐，合并时直接转成流资产。"""

    id: str
    tool: str
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    expects: list[str] = field(default_factory=list)
    claim: str = ""
    args: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Step":
        return cls(id=str(raw.get("id") or ""),
                   tool=str(raw.get("tool") or ""),
                   reads=list(raw.get("reads") or []),
                   writes=list(raw.get("writes") or []),
                   expects=list(raw.get("expects") or []),
                   claim=str(raw.get("claim") or ""),
                   args=dict(raw.get("args") or {}))


@dataclass
class Subgraph:
    """一个执行层交回的子图。`agent` 用于溯源：这条流是谁画的。"""

    agent: str
    module: str
    steps: list[Step] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)    # 边界入口（上游输出或 external）
    outputs: list[str] = field(default_factory=list)   # 边界出口

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Subgraph":
        return cls(agent=str(raw.get("agent") or "unknown"),
                   module=str(raw.get("module") or ""),
                   steps=[Step.from_dict(s) for s in raw.get("steps") or []],
                   inputs=list(raw.get("inputs") or []),
                   outputs=list(raw.get("outputs") or []))

    def to_dict(self) -> dict[str, Any]:
        return {"agent": self.agent, "module": self.module,
                "inputs": list(self.inputs), "outputs": list(self.outputs),
                "steps": [{"id": s.id, "tool": s.tool, "reads": s.reads,
                           "writes": s.writes, "expects": s.expects,
                           "claim": s.claim, "args": s.args}
                          for s in self.steps]}

    def writes(self) -> set[str]:
        return {h for s in self.steps for h in s.writes}


class MergeError(Exception):
    """合并不成立。消息必须指到**具体句柄**，否则没法修。"""


def _flow_id(step: Step) -> str:
    """内容寻址：同样的步骤只该是一条流（C8）。"""
    key = json.dumps({"tool": step.tool, "args": step.args,
                      "reads": sorted(step.reads), "writes": sorted(step.writes),
                      "expects": step.expects},
                     ensure_ascii=False, sort_keys=True)
    return f"flow.{step.tool}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"


@dataclass
class MergeReport:
    flows: int = 0
    deduped: int = 0
    order: list[str] = field(default_factory=list)
    provenance: dict[str, list[str]] = field(default_factory=dict)  # flow_id → agents
    boundary: list[tuple[str, str]] = field(default_factory=list)   # (from_module, handle)

    def describe(self) -> str:
        agents = {a for v in self.provenance.values() for a in v}
        return (f"合并 {self.flows} 条流（去重 {self.deduped}），"
                f"来自 {len(agents)} 个执行层，边界交接 {len(self.boundary)} 处")


def merge(subs: Iterable[Subgraph], *, route_id: str, task_class: str,
          order_hint: list[str] | None = None) -> tuple[AssetSet, MergeReport]:
    """把若干子图合并成一条路线。

    合并顺序：先按 `order_hint`（子模块顺序），否则按输入顺序。
    每个子图的 `inputs` 必须已被**之前的子图输出**或 external 满足。
    """
    subs = list(subs)
    if not subs:
        raise MergeError("没有子图，无法合并")

    if order_hint:
        index = {m: i for i, m in enumerate(order_hint)}
        subs.sort(key=lambda s: index.get(s.module, len(index)))

    produced: dict[str, str] = {}          # 句柄 → 产出它的 flow_id
    assets: dict[str, Asset] = {}
    children: list[str] = []
    report = MergeReport()
    available: set[str] = set(EXTERNAL)    # 已可读的句柄

    for sub in subs:
        # ---- 边界：入口必须已满足 ----
        for handle in sub.inputs:
            if handle not in available and handle not in produced:
                raise MergeError(
                    f"子图 {sub.module} 需要 {handle!r}，但没有任何上游产出它"
                    f"（已可用：{sorted(available) or '无'}）")

        local_written: dict[str, str] = {}
        for step in sub.steps:
            # ---- 步骤级：reads 必须有来源 ----
            for handle in step.reads:
                if handle not in available and handle not in local_written \
                        and handle not in produced:
                    raise MergeError(
                        f"子图 {sub.module} 的步骤 {step.id} 读取 {handle!r}，"
                        f"但此前没有任何步骤产出它")
            # ---- 冲突：同一句柄被不同步骤写 ----
            for handle in step.writes:
                owner = local_written.get(handle) or produced.get(handle)
                if owner and owner != _flow_id(step):
                    raise MergeError(
                        f"句柄 {handle!r} 被多个步骤写：{owner} 与 "
                        f"{_flow_id(step)}（子图 {sub.module}/{step.id}）")

            fid = _flow_id(step)
            if fid in assets:                       # 相同步骤：去重，不重复训练
                report.deduped += 1
            else:
                assets[fid] = Asset(
                    id=fid, kind=AssetKind.FLOW,
                    why=Rationale(claim=step.claim or f"{step.tool} 是本子模块的一步",
                                  evidence=[f"agent:{sub.agent}",
                                            f"module:{sub.module}"]),
                    action=Action(step.tool, dict(step.args)),
                    reads=list(step.reads), writes=list(step.writes),
                    expects=list(step.expects),
                    notes=f"由执行层 {sub.agent} 在子模块 {sub.module} 中画出",
                )
                report.flows += 1
                children.append(fid)

            report.provenance.setdefault(fid, [])
            if sub.agent not in report.provenance[fid]:
                report.provenance[fid].append(sub.agent)

            for handle in step.writes:
                local_written[handle] = fid
                produced[handle] = fid
                available.add(handle)

        # ---- 边界：出口必须真的产出了 ----
        for handle in sub.outputs:
            if handle not in local_written and handle not in produced:
                raise MergeError(
                    f"子图 {sub.module} 声明输出 {handle!r}，但没有步骤写它")
            report.boundary.append((sub.module, handle))

    if len(set(children)) != len(children):
        raise MergeError("合并后出现重复子节点——去重逻辑有误")

    assets[route_id] = Asset(
        id=route_id, kind=AssetKind.ROUTE,
        why=Rationale(
            claim=f"由 {len(subs)} 个子图合并而成，每个执行层只画自己那一段",
            evidence=[f"modules:{','.join(s.module for s in subs)}"]),
        entry=Precondition(all_of=[f"phase == {task_class}"]),
        children=children,
    )
    report.order = list(children)
    return AssetSet(assets=assets, roots=[route_id]), report
