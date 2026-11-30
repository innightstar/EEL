"""训练/推理的摊销账：这套资产服务多少次才回本。

架构上一直说"训练期贵、推理期便宜"，但从没算过**回本点**。没有这个数，
"训练期成本高是正常的"就只是一句话，无法判断某次训练值不值。

三个量必须分清，混在一起就会算错：

| 量 | 含义 | 谁付 |
|---|---|---|
| **训练成本** | 探索、消融、裁决跑掉的全部面积 | 一次性 |
| **推理成本（优化后）** | 冻结资产上跑一次的面积 | 每次 |
| **推理成本（优化前）** | 没有这套资产时跑一次的面积 | 每次 |

回本点 = 训练成本 / 每次省下的面积。

两条必须写进结论的前提：

1. **只在同一任务类内摊销。** 分布变了就要重新训练，摊销归零重来。
2. **固化 = 停止自适应。** 冻结后的资产不再随任务漂移；省下的成本对应的正是
   这份"不再学习"的代价。这不是缺点，是选择，但必须在账上写明白。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Account:
    task_class: str
    training_area: float = 0.0        # 一次性
    serve_area_frozen: float = 0.0    # 每次（优化后）
    serve_area_before: float = 0.0    # 每次（优化前）
    training_steps: int = 0
    inferences: int = 0               # 已服务的次数

    @property
    def saved_per_inference(self) -> float:
        return self.serve_area_before - self.serve_area_frozen

    @property
    def break_even(self) -> float | None:
        """回本需要多少次推理。省不出成本时返回 None（不是 0，也不是无穷）。"""
        saved = self.saved_per_inference
        if saved <= 0:
            return None
        return self.training_area / saved

    @property
    def paid_back(self) -> bool:
        need = self.break_even
        return need is not None and self.inferences >= need

    def net(self, inferences: int | None = None) -> float:
        """净收益（正 = 已回本并有盈余），按累计面积算。"""
        n = self.inferences if inferences is None else inferences
        return n * self.saved_per_inference - self.training_area

    def describe(self) -> str:
        need = self.break_even
        if need is None:
            return (f"{self.task_class}: 训练 {self.training_area:.0f} 面积，"
                    f"但每次没省下成本（{self.saved_per_inference:+.1f}）→ 这笔训练不划算")
        state = "已回本" if self.paid_back else "未回本"
        return (f"{self.task_class}: 训练 {self.training_area:.0f} 面积 / "
                f"{self.training_steps} 步；每次省 {self.saved_per_inference:.1f}；"
                f"回本需 {need:.1f} 次推理；已服务 {self.inferences} 次 → {state}")


def account(
    task_class: str,
    training_area: float,
    serve_area_frozen: float,
    serve_area_before: float,
    training_steps: int = 0,
    inferences: int = 0,
) -> Account:
    return Account(
        task_class=task_class,
        training_area=training_area,
        serve_area_frozen=serve_area_frozen,
        serve_area_before=serve_area_before,
        training_steps=training_steps,
        inferences=inferences,
    )


@dataclass
class Payback:
    accounts: list[Account] = field(default_factory=list)

    @property
    def total_training(self) -> float:
        return sum(a.training_area for a in self.accounts)

    @property
    def total_saved(self) -> float:
        return sum(a.saved_per_inference for a in self.accounts)

    def describe(self) -> str:
        lines = [a.describe() for a in self.accounts]
        if not self.accounts:
            return "没有可摊销的任务类"
        lines.append(f"合计：训练 {self.total_training:.0f} 面积，"
                     f"每次共省 {self.total_saved:.1f}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# 训练到哪一档：用回本点做决策，不靠人拍脑袋
# ---------------------------------------------------------------------------

TRAIN_NONE = "none"
TRAIN_CAPABILITY = "capability"
TRAIN_BOTH = "both"

# 安全边际：正好在回本点上下注，等于赌"调用量预估是准的"。留 1.5 倍。
DEFAULT_SAFETY = 1.5


@dataclass
class Decision:
    train: str
    reasons: list[str] = field(default_factory=list)
    note: str = ""

    def describe(self) -> str:
        head = {"none": "不训练（直接用现有路线）",
                "capability": "只补能力（训到能交付为止）",
                "both": "补能力 + 压缩成本"}[self.train]
        body = "；".join(self.reasons)
        return f"→ {head}" + (f"\n   理由：{body}" if body else "") + \
               (f"\n   附注：{self.note}" if self.note else "")


def decide(
    quality_now: float,
    expected_inferences: int | None,
    capability: Account | None = None,
    compression: Account | None = None,
    safety: float = DEFAULT_SAFETY,
) -> Decision:
    """给定预估调用量，决定训练到哪一档。

    两条硬规则，顺序不能调：

    1. **做不成就必须补能力**——质量没到 1，服务出来也是废品。这时不讨论回本，
       回本点只用来回答"这个任务类值不值得接"。
    2. **压缩是可选的**——只有在预估调用量明显超过回本点时才做。调用量未知时
       一律不做，因为它的回本点通常高一个数量级。
    """
    reasons: list[str] = []
    need_capability = quality_now < 1.0

    if need_capability:
        reasons.append(f"当前质量 {quality_now:.2f} < 1.00，不补能力就无法交付")

    comp_worth = False
    if compression is not None:
        need = compression.break_even
        if need is None:
            reasons.append("压缩省不出面积，不做")
        elif expected_inferences is None:
            reasons.append(f"调用量未知；压缩回本需 {need:.0f} 次，不确定前不做")
        elif expected_inferences < need * safety:
            reasons.append(f"预估 {expected_inferences} 次 < 回本 {need:.0f} 次"
                           f"×{safety:g}，压缩不划算")
        else:
            comp_worth = True
            reasons.append(f"预估 {expected_inferences} 次 ≥ 回本 {need:.0f} 次"
                           f"×{safety:g}，压缩划算")

    if need_capability and comp_worth:
        return Decision(TRAIN_BOTH, reasons)
    if need_capability:
        note = ""
        if capability is not None and capability.break_even is not None:
            note = (f"仅从面积看，补能力这笔要 {capability.break_even:.0f} 次推理回本；"
                    f"低于这个数时，接这个任务类本身就需要业务理由")
        return Decision(TRAIN_CAPABILITY, reasons, note)
    if comp_worth:
        return Decision(TRAIN_BOTH, reasons)
    return Decision(TRAIN_NONE, reasons)

