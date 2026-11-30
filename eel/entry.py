"""EEL 入口（AgentFactory V2）：一个门，三种走向。

V1 的问题：训练、收敛、执行是三个脚本，谁先谁后靠人记。人一换、时间一长，
就会"拿还没收敛的资产去执行"或者"把已经收敛的类又训一遍"。

V2 的形状：**入口自己判断该干嘛**，然后再把活派给被授权的角色。

```
                    ┌──────────── 入口 ────────────┐
   任务 ──▶ 识别阶段 │ serving / training / explore │ ──▶ 派发
                    └──────────────────────────────┘
        │                    │                        │
   有冻结 AgentSet      有未完成的训练状态        什么都没有
   且 readiness 通过     （日志/仓库里有痕迹）     （新任务类）
        ▼                    ▼                        ▼
     直接执行            接着训练                  初步探索
```

识别只看**磁盘证据**，不看内存、不看时间戳：

| 证据 | 判定 |
|---|---|
| 冻结的 AgentSet + readiness 通过 | `serving` |
| 冻结的 AgentSet，但 readiness 未通过 | `training`（先把 readiness 补上） |
| 没有冻结集，但训练日志/资产仓有记录 | `training`（从断点续） |
| 两者都没有 | `explore` |

"主导控制流"的具体含义：**阶段判定、预算、何时停手、何时请人，全在入口里**，
不由模型决定。模型只在被授权的角色里工作（提议、对抗校验），角色之外的判断
一律不采纳。

上下文控制与对抗校验由 subagent 承担——但不是"抓一个 agent 让它自由发挥"，
而是给每个 subagent **一个窄角色 + 一份切片上下文**：

- `proposer`：只看简报（投影后的选项 + 判别元信息），输出一个选择；
- `adversary`：只看候选与它的 why，任务是**构造反例**，而不是再判断一次好快。
  它的结论只作升级依据，不作裁决依据——裁决仍在确定性代码里。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

SERVING = "serving"
TRAINING = "training"
EXPLORE = "explore"


# ---------------------------------------------------------------------------
# 识别
# ---------------------------------------------------------------------------


@dataclass
class EntryState:
    task_class: str
    phase: str
    reason: str
    resume_round: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        tail = f"，从第 {self.resume_round} 轮续" if self.phase == TRAINING else ""
        return f"[{self.phase}] {self.reason}{tail}"


def classify(
    task_class: str,
    *,
    frozen_ready: bool | None,
    has_journal: bool,
    journal_rounds: int = 0,
    journal_finished: bool = False,
    has_assets: bool = False,
    converged: bool = False,
) -> EntryState:
    """按磁盘证据判定阶段。参数全部是"看到的事实"，不是"猜的状态"。

    优先级：能执行就执行（最快兑现价值），否则能续训就续训，最后才探索。
    """
    if frozen_ready is True:
        return EntryState(task_class, SERVING,
                          "已冻结 AgentSet 且 readiness 通过",
                          evidence={"frozen": True})
    if frozen_ready is False:
        return EntryState(task_class, TRAINING,
                          "已冻结但 readiness 未通过，需补齐验证",
                          evidence={"frozen": True, "readiness": False})
    if has_journal and not journal_finished:
        return EntryState(task_class, TRAINING,
                          f"训练日志显示进行到第 {journal_rounds} 轮",
                          resume_round=journal_rounds + 1,
                          evidence={"journal_rounds": journal_rounds})
    if converged and has_assets:
        # 收敛 ≠ 可执行。还差一步：冻结成 AgentSet 并过 readiness。
        return EntryState(task_class, TRAINING,
                          "已收敛但还没冻结成 AgentSet",
                          evidence={"converged": True})
    if has_assets:
        return EntryState(task_class, TRAINING,
                          "资产仓里有这个类的资产，但没有收敛证据",
                          evidence={"assets": True})
    return EntryState(task_class, EXPLORE,
                      "没有冻结集、没有训练痕迹、没有资产：新任务类",
                      evidence={})


# ---------------------------------------------------------------------------
# 角色：subagent 只在这三个位置被调用
# ---------------------------------------------------------------------------


class Subagent(Protocol):
    """被授权的角色执行者。真实实现可以是模型、可以是规则、可以是平台 subagent。"""

    name: str

    def run(self, role: str, payload: dict[str, Any]) -> dict[str, Any]: ...


ROLE_PROPOSER = "proposer"
ROLE_ADVERSARY = "adversary"


@dataclass
class Finding:
    """对抗校验的产出：一个**具体反例**，不是一句"我觉得有风险"。"""

    breaks: bool
    counterexample: str = ""
    severity: str = "info"          # info / warn / block

    def describe(self) -> str:
        if not self.breaks:
            return "未找到反例"
        return f"[{self.severity}] 反例：{self.counterexample}"


def adversarial_check(agent: Subagent, candidate: dict[str, Any],
                      context_slice: dict[str, Any] | None = None) -> Finding:
    """把候选交给 adversary，只要它**构造反例**。

    注意这里刻意不给它"要不要接受"的权力：它返回的是反例，不是裁决。
    """
    payload = {"candidate": candidate, "context": context_slice or {}}
    out = agent.run(ROLE_ADVERSARY, payload) or {}
    return Finding(breaks=bool(out.get("breaks")),
                   counterexample=str(out.get("counterexample") or ""),
                   severity=str(out.get("severity") or "warn"))


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    task_class: str
    phase: str
    status: str                     # done / refused / failed / abandoned
    detail: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        return f"{self.phase} → {self.status}  {self.detail}"


class Entry:
    """唯一入口。三种阶段各有一个执行器，由调用方注入（可测试、可替换）。"""

    def __init__(self, *, serve: Callable, train: Callable, explore: Callable,
                 strict_adversary: bool = False) -> None:
        self.serve_fn = serve
        self.train_fn = train
        self.explore_fn = explore
        self.strict = strict_adversary

    def run(self, task_class: str, state: EntryState, payload: dict[str, Any] | None = None) -> Outcome:
        payload = dict(payload or {})
        if state.phase == SERVING:
            result = self.serve_fn(task_class, payload)
            return Outcome(task_class, SERVING, result.get("status", "done"), result)
        if state.phase == TRAINING:
            result = self.train_fn(task_class, payload, state.resume_round)
            return Outcome(task_class, TRAINING, result.get("status", "done"), result)
        result = self.explore_fn(task_class, payload)
        return Outcome(task_class, EXPLORE, result.get("status", "done"), result)


def explore_allowed(has_assets: bool) -> tuple[bool, str]:
    """探索阶段的护栏：**已有资产时不许重新探索**。

    这条是事故换来的。一次误判把"已收敛的类"当成了新任务，explore 路径
    直接把初始资产写进同一个仓库，**覆盖掉了收敛状态**。
    靠 git 回退才找回（`reset --hard ed9f412`）。

    正确姿态：探索只能往空仓库里写；仓库里已有这个类的资产，
    就该走训练（续跑/冻结），而不是从头再来。
    """
    if has_assets:
        return False, "仓库里已有该类的资产，探索会覆盖它；应走训练或冻结"
    return True, ""


def gate_on_finding(finding: Finding, strict: bool) -> tuple[bool, str]:
    """对抗结果怎么用：默认只升级，不阻断；`strict` 时才阻断。

    为什么默认不阻断：反例是**线索**，不是判决。让它直接改写状态，
    等于把裁决权交给概率组件（违反 C10）。
    """
    if not finding.breaks:
        return True, ""
    if strict and finding.severity == "block":
        return False, f"对抗校验阻断：{finding.counterexample}"
    return True, f"对抗校验提示（{finding.severity}）：{finding.counterexample}"
