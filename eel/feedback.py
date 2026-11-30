"""反馈 Agent：读简报，提候选。**不做裁决**。

分工是这一层的全部意义：

| 谁 | 负责 | 不负责 |
|---|---|---|
| Agent（模型） | 读简报，决定"下一步试什么" | 判定"行不行" |
| 硬层（`intake.adjudicate`） | 配对比较 + 基准对照，接受或拒绝 | 想方案 |

为什么要这样切：**评价数据太多、维度太多**，硬编码把"指标 → 动作"写死，
每加一个维度就要改一次规则。让 Agent 去消化这些维度，硬层只保留可复核的判据。

为什么不能反过来（让 Agent 也裁决）：它是概率的、会编因果。我们实测过三次同一类
错误——"质量为 0 时面积下降"被当成进步。裁决必须留在确定性代码里。

这里提供一个**确定性的参考实现** `RuleFeedback`：
- 它不是"更强的 agent"，只是证明接口能跑通；
- 真正接模型时，换掉 `propose` 的实现即可，硬层一个字都不用改。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .brief import Brief, Option


@dataclass
class Feedback:
    """Agent 的输出：选了哪个选项 + 一句话理由。空 choice = 无合适动作。"""

    choice: str | None
    why: str
    escalate: bool = False        # True = 交给模型/人，而不是继续自动试


@dataclass
class Proposal:
    """实际交给硬层的东西：选项 id + 理由 + 提案者。"""

    option_id: str
    why: str
    author: str = "agent"


class FeedbackAgent(Protocol):
    name: str

    def propose(self, brief: Brief) -> Feedback: ...


class RuleFeedback:
    """确定性参考实现：三条规则，覆盖"补齐 → 压缩 → 停手"。"""

    name = "rule-feedback"

    def propose(self, brief: Brief) -> Feedback:
        rejected = {r["id"] for r in brief.recent_rejects}

        # 1. 还没对上基准 → 先补齐能力（gap 类选项优先）
        if brief.quality < 1.0:
            gaps = [o for o in brief.options
                    if o.id not in rejected and o.id.startswith(("plan", "add"))]
            if gaps:
                return Feedback(gaps[0].id,
                                f"与基准不一致（{brief.quality:.2f}），先补能力")
            # 没有补齐选项 → 不该继续自动试
            return Feedback(None, "对不上基准，且没有补齐类候选", escalate=True)

        # 2. 已可交付 → 压缩成本（压缩类选项里挑一个没被拒过的）
        if brief.budget.get("compress", True):
            cuts = [o for o in brief.options
                    if o.id not in rejected and o.id.startswith("compress")]
            if cuts:
                return Feedback(cuts[0].id,
                                f"可交付，压缩成本（当前均面积 {brief.area:.1f}）")

        # 3. 没有可压缩的 → 收敛
        return Feedback(None, "已可交付且没有未被拒的压缩候选")
