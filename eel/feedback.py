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

    def to_dict(self) -> dict:
        return {"choice": self.choice, "why": self.why, "escalate": self.escalate}

    @classmethod
    def from_dict(cls, raw: dict) -> "Feedback":
        choice = raw.get("choice")
        return cls(choice=str(choice) if choice else None,
                   why=str(raw.get("why") or ""),
                   escalate=bool(raw.get("escalate")))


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


# ---------------------------------------------------------------------------
# 接真模型的位置：**只规定契约，不规定传输**
# ---------------------------------------------------------------------------

PROMPT_HEAD = """你在为一个「经验资产库」做决策。下面是当前局面的简报，
以及可选的下一步动作。请只输出一个 JSON 对象，不要输出别的：

{"choice": "<选项 id 或 null>", "why": "<一句话理由>", "escalate": false}

规则：
- 只能从「可选项」里选；没有合适的就 choice=null 且 escalate=true；
- 已经可交付时优先压缩成本；对不上基准时优先补能力；
- 最近被拒过的选项不要原样重提。

"""


class ModelFeedback:
    """用任意「文本进 / 文本出」的调用者接模型。

    **传输不在这里**：`call` 由外部注入——可以是一条 DeepSeek API 请求、
    一次 ACP `session/prompt`、或者平台内的 subagent 调用。EEL 只关心
    「给一段简报，拿回一个选择」。

    解析是防御性的：输出不合法、选了不存在的选项、理由为空，一律降级为
    escalate，而不是照它说的走。这条比调用本身重要——我们实测过模型会把
    「质量为 0 时面积下降」当成进步。
    """

    name = "model-feedback"

    def __init__(self, call) -> None:
        self._call = call

    def propose(self, brief: Brief) -> Feedback:
        text = self._call(PROMPT_HEAD + brief.to_text())
        return parse_feedback(text, brief)


def parse_feedback(text: str, brief: Brief) -> Feedback:
    """把模型输出解析成 Feedback。任何可疑情况都降级为 escalate。"""
    import json
    import re

    raw = (text or "").strip()
    if not raw:
        return Feedback(None, "模型没有返回内容", escalate=True)

    block = raw
    fenced = re.search(r"```(?:json)?\s*(.+?)```", raw, re.S)
    if fenced:
        block = fenced.group(1)
    else:
        brace = re.search(r"\{.*\}", raw, re.S)
        if brace:
            block = brace.group(0)

    try:
        payload = json.loads(block)
    except json.JSONDecodeError:
        return Feedback(None, f"模型输出不是合法 JSON：{raw[:80]}", escalate=True)
    if not isinstance(payload, dict):
        return Feedback(None, "模型输出不是 JSON 对象", escalate=True)

    choice = payload.get("choice")
    why = str(payload.get("why") or "").strip()
    escalate = bool(payload.get("escalate"))

    if choice is None or choice == "":
        return Feedback(None, why or "模型没有给出选择", escalate=True)

    valid = {o.id for o in brief.options}
    rejected = {r["id"] for r in brief.recent_rejects}
    if choice not in valid:
        return Feedback(None, f"模型选了不存在的选项 {choice!r}", escalate=True)
    if choice in rejected:
        return Feedback(None, f"模型重提了被拒过的选项 {choice!r}", escalate=True)
    if not why:
        return Feedback(None, f"模型选了 {choice!r} 但没给理由", escalate=True)
    return Feedback(choice, why)
