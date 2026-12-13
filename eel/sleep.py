"""睡眠与巩固：把"学到累"接上人的节奏。

## 两个目标，两套机制

你说"学到累"是为了两件事，它们的约束方式其实不同：

| 目标 | 机制 | 性质 |
|---|---|---|
| **token 成本** | 硬预算：每小时/每天多少 token | 外部限制（不许） |
| **模拟人的学习** | 精力耗尽 → 停；睡眠 → 回满 + 巩固 | 内部状态（不能） |

混在一起会互相破坏：只按 token 限，它会"匀速学"；只按精力限，账单不可控。

## 人的学习有三个特征，我们只做了第一个

| 特征 | 现状 |
|---|---|
| 一次学不了太多 | ✅ 学习精力 |
| **睡眠后记忆巩固** | ❌ 只是回满精力 |
| **间隔重复** | ❌ 学过的不会回头复习 |

这一层补"睡眠巩固"：长时间空闲 = 睡一觉，醒来做三件事：

1. 学习精力回满
2. 心情回升
3. **重写自画像**（把短期学到的东西整理进长期叙述）

这就是人的"睡一觉想通了"——不是玄学，是 consolidation。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class SleepConfig:
    idle_threshold_s: float = 6 * 3600      # 6 小时没互动 = 睡过一觉
    min_study_to_sleep: float = 0.9         # 已经满电就别"睡"了
    refresh_story: bool = True              # 醒来重写自画像

    def to_dict(self) -> dict[str, Any]:
        return {"idle_threshold_s": self.idle_threshold_s,
                "min_study_to_sleep": self.min_study_to_sleep,
                "refresh_story": self.refresh_story}


@dataclass
class SleepResult:
    slept: bool
    reason: str = ""
    energy_before: float = 0.0
    study_before: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"slept": self.slept, "reason": self.reason,
                "energy_before": round(self.energy_before, 2),
                "study_before": round(self.study_before, 2)}


def should_sleep(behaviour: Any, config: SleepConfig,
                 now: float | None = None) -> SleepResult:
    """判断是不是"睡过一觉"了。只看两件事：空了多久、精力是不是早就满了。"""
    import time

    now = now or time.time()
    state = behaviour.state
    last = float(getattr(state, "last_interaction", 0) or 0)
    if not last:
        return SleepResult(False, "从未交互")
    idle = now - last
    if idle < config.idle_threshold_s:
        return SleepResult(False, f"只空了 {idle / 3600:.1f} 小时")
    if state.study >= config.min_study_to_sleep:
        return SleepResult(False, "学习精力还没消耗，不需要睡")
    return SleepResult(True, f"空了 {idle / 3600:.1f} 小时且精力见底",
                       energy_before=state.energy,
                       study_before=state.study)


def sleep(behaviour: Any, config: SleepConfig,
          now: float | None = None) -> SleepResult:
    """睡一觉：恢复精力、心情回升，并把"该巩固了"这件事报出去。"""
    result = should_sleep(behaviour, config, now)
    if not result.slept:
        return result
    state = behaviour.state
    state.study = 1.0
    state.energy = 1.0
    state.mood = max(state.mood, 0.1) + 0.05
    state.mood = min(1.0, state.mood)
    # 睡醒时把 last_interaction 推到"刚醒"，避免下一次又判成睡过
    import time

    state.last_interaction = now or time.time()
    try:
        behaviour._save()
    except Exception:
        pass
    return result
