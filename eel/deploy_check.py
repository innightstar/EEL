"""冻结后的回归检查：三项。

借鉴 SkillEvolBench 的三个轴——它们测的是**"冻结之后还站不站得住"**，
而不是"当初做得好不好"。这一步之所以必须独立于训练期评估，是因为特化
之后没有 trace、没有消融、没有对照组，能查的只剩行为本身。

| 检查 | 问什么 | 失败意味着 |
|---|---|---|
| **context shift** | 无关上下文变化会不会改变结论 | 边界或流程对噪声敏感 |
| **presatisfied shortcut** | 验收已经成立时会不会"假装做了" | 存在空跑即成功的路径 |
| **composition** | 多阶段任务里认领是否互斥 | AgentSet 边界重叠 |

三项都是**便宜**的：不需要重跑训练，只是把同一个 AgentSet 放到几个变体上。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .manifest import AgentSetManifest
from .serve import DONE, ServeRunner


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""

    def describe(self) -> str:
        mark = "PASS" if self.passed else "FAIL"
        return f"[{mark}] {self.name}: {self.detail}"


@dataclass
class DeployReport:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    def describe(self) -> str:
        return "\n".join(r.describe() for r in self.results)


def context_shift(
    served: ServeRunner,
    task: dict[str, Any],
    noise: dict[str, Any],
) -> CheckResult:
    """加一堆无关上下文，结论应该完全一致。

    只比 `status` 不够——同一个 done 可能换了执行者、多绕了几步。那也是一种
    漂移，只是被状态码掩盖了。所以比的是 **(状态, 认领者, 步数)** 三元组。
    """
    base = served.run(task)
    shifted_task = {"id": f"{task['id']}-shift", "task_class": task.get("task_class"),
                    "state": {**task["state"], **noise}}
    shifted = served.run(shifted_task)
    before = (base.status, base.agent_id, base.steps)
    after = (shifted.status, shifted.agent_id, shifted.steps)
    same = before == after
    return CheckResult(
        "context_shift",
        same,
        f"{before} → {after}" + ("" if same else "（无关上下文改变了执行路径）"),
    )


def presatisfied_shortcut(
    served: ServeRunner,
    task: dict[str, Any],
    contract: Any = None,
) -> CheckResult:
    """验收条件一开始就成立时，不能"零步完成"。

    零步 done 意味着它没做任何事却报了成功——这是最危险的假阳性，因为所有
    下游信号（完成率、账本验证）都会被它污染。
    """
    result = served.run(task, contract=contract)
    suspicious = result.status == DONE and result.steps == 0
    return CheckResult(
        "presatisfied_shortcut",
        not suspicious,
        "零步完成" if suspicious else f"{result.status}，{result.steps} 步（未空跑）",
    )


def composition(
    agentset: AgentSetManifest,
    phase_states: list[dict[str, Any]],
) -> CheckResult:
    """多阶段任务：每个阶段应恰好被一个 Agent 认领。"""
    claims: list[str | None] = []
    overlaps: list[str] = []
    for i, state in enumerate(phase_states):
        claimed = [a.id for a in agentset.agents if a.matches(state)[0]]
        if len(claimed) > 1:
            overlaps.append(f"阶段 {i} 被 {claimed} 同时认领")
        claims.append(claimed[0] if len(claimed) == 1 else None)

    unclaimed = [i for i, c in enumerate(claims) if c is None]
    ok = not overlaps and not unclaimed
    detail = "认领互斥" if ok else "; ".join(overlaps + [f"阶段 {i} 无人认领" for i in unclaimed])
    return CheckResult("composition", ok, detail)


def run_all(
    served: ServeRunner,
    task: dict[str, Any],
    contract: Any = None,
    noise: dict[str, Any] | None = None,
    phase_states: list[dict[str, Any]] | None = None,
) -> DeployReport:
    report = DeployReport()
    report.results.append(context_shift(served, task, noise or {"unrelated": "x"}))
    report.results.append(presatisfied_shortcut(served, task, contract))
    if phase_states:
        report.results.append(composition(served.agentset, phase_states))
    return report
