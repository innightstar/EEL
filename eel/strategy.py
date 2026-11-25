"""策略配比：把变异预算按 创新 / 优化 / 修复 分配。

为什么必须**显式配比**，而不是让优化器自己选：创新天然高方差、低即时收益，
任何以结果为导向的优化都会把它当噪声切掉。所以创新是**配额**，不是目标项。

四种预设借自 Evolver 的 GEP 策略（比例可调，语义照搬）：

| 预设 | 创新 | 优化 | 修复 | 适用 |
|---|---|---|---|---|
| balanced | 50% | 30% | 20% | 日常稳定运行 |
| innovate | 80% | 15% | 5% | 系统稳定、要铺新方向 |
| harden | 20% | 40% | 40% | 大改之后专注稳定 |
| repair-only | 0% | 20% | 80% | 事故状态 |

一个容易被忽略的细节：整数预算用最大余数法分配，并且**只要预算够，每类至少 1 个**
——配额被四舍五入抹成 0，等于悄悄取消了创新。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

INNOVATE = "innovate"
OPTIMIZE = "optimize"
REPAIR = "repair"

CATEGORIES = (INNOVATE, OPTIMIZE, REPAIR)


@dataclass(frozen=True)
class Strategy:
    name: str
    innovate: float
    optimize: float
    repair: float

    def weights(self) -> dict[str, float]:
        total = self.innovate + self.optimize + self.repair
        if total <= 0:
            raise ValueError(f"{self.name}: 配比总和必须为正")
        return {
            INNOVATE: self.innovate / total,
            OPTIMIZE: self.optimize / total,
            REPAIR: self.repair / total,
        }

    def allocate(self, budget: int) -> dict[str, int]:
        """整数预算分配：最大余数法，且每类尽量不归零。"""
        if budget <= 0:
            return {c: 0 for c in CATEGORIES}
        weights = self.weights()
        raw = {c: weights[c] * budget for c in CATEGORIES}
        floors = {c: int(raw[c]) for c in CATEGORIES}
        leftover = budget - sum(floors.values())
        order = sorted(CATEGORIES, key=lambda c: (raw[c] - floors[c], weights[c]), reverse=True)
        for i in range(leftover):
            floors[order[i % len(order)]] += 1

        # 只要预算够，保证每类都有份——否则"创新"会被四舍五入抹掉
        if budget >= len(CATEGORIES):
            for c in CATEGORIES:
                if floors[c] == 0:
                    donor = max(CATEGORIES, key=lambda x: floors[x])
                    if floors[donor] > 1:
                        floors[donor] -= 1
                        floors[c] += 1
        return floors

    def describe(self) -> str:
        w = self.weights()
        return (f"{self.name}: 创新 {w[INNOVATE]:.0%} / 优化 {w[OPTIMIZE]:.0%} / "
                f"修复 {w[REPAIR]:.0%}")


PRESETS = {
    "balanced": Strategy("balanced", 0.50, 0.30, 0.20),
    "innovate": Strategy("innovate", 0.80, 0.15, 0.05),
    "harden": Strategy("harden", 0.20, 0.40, 0.40),
    "repair-only": Strategy("repair-only", 0.0, 0.20, 0.80),
}


def get(name: str) -> Strategy:
    try:
        return PRESETS[name]
    except KeyError:
        raise KeyError(f"未知策略 {name!r}，可用：{sorted(PRESETS)}") from None


def classify(change: dict[str, Any]) -> str:
    """把一次改动归类。归类错了，配比就白设了，所以规则要写死不要猜。

    依据是**改动的形状**，不是改动的理由：
    - 拓扑变化（加路线/加点/挂子树）→ 创新
    - 同结构内的参数、承诺、顺序调整 → 优化
    - 针对某条反例/违约的修正 → 修复（优先级最高，压过形状）
    """
    if change.get("fixes_counterexample") or change.get("counterexample_ref"):
        return REPAIR
    kind = str(change.get("kind", "")).lower()
    if kind in {"add_route", "add_point", "add_subtree", "new_asset"}:
        return INNOVATE
    if kind in {"change_expects", "change_entry", "retune", "reorder", "change_args"}:
        return OPTIMIZE
    if kind in {"repair", "fix"}:
        return REPAIR
    # 形状未知时按"优化"处理：它是最保守的一类，不会让预算偏向创新或修复
    return OPTIMIZE
