"""行为层：让 LLM 在**行为**上像人，而不是在权重上像人。

## 为什么行为层可行

人像人的地方，很多不在"想得多深"，而在：

- 有**状态**：累了回得短，兴致高了会多说两句
- 有**节奏**：白天活跃、深夜敷衍；刚聊完不黏人
- 有**偏好随时间漂移**：最近老聊某个话题，会更常提
- 会**敷衍**：没兴趣时只回"嗯"
- 会**主动**，也会**忍住**

这些都可以建模成几个标量 + 一个策略函数，不需要改模型。

## 状态

| 量 | 含义 | 怎么变 |
|---|---|---|
| `energy` | 精力 | 每轮 -x，空闲 +y，深夜恢复慢 |
| `mood` | 情绪（-1..1） | 被夸 +，被骂 −，缓慢回归 |
| `curiosity` | 想说话的冲动 | 长时间没聊 +，被打断 − |
| `attention` | 本次消息值多少注意 | 被点名/提问 +，闲聊 − |

## 策略

`decide()` 输出四种动作之一，并给理由：

| 动作 | 什么时候 |
|---|---|
| `ignore` | 精力低 + 不点名 + 群聊 |
| `terse` | 精力低或兴致低，但该回 |
| `reply` | 正常回应 |
| `initiate` | 好奇心高 + 安静够久 |

关键点：**同一个问题，不同状态下的回复应该不一样**——
这才是"像人"，也是可测的（温度不变，行为变）。
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ACTIONS = ("ignore", "terse", "reply", "initiate")


@dataclass
class State:
    energy: float = 0.8          # 0..1
    mood: float = 0.1            # -1..1
    curiosity: float = 0.3       # 0..1
    study: float = 1.0           # 学习精力：探索/学习消耗，随时间恢复
    last_interaction: float = 0.0
    turns_today: int = 0
    day: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"energy": round(self.energy, 3),
                "study": round(self.study, 3),
                "mood": round(self.mood, 3),
                "curiosity": round(self.curiosity, 3),
                "last_interaction": self.last_interaction,
                "turns_today": self.turns_today, "day": self.day}


@dataclass
class Behaviour:
    state: State = field(default_factory=State)
    path: Path | None = None
    # 每分钟空闲恢复的精力；每轮消耗的精力
    energy_per_turn: float = 0.04
    energy_recover_per_min: float = 0.01
    curiosity_recover_per_min: float = 0.01
    now: Any = time.time

    def __post_init__(self) -> None:
        if self.path is not None:
            self._load()

    # ---- 持久化 ----
    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        self.state = State(
            energy=float(raw.get("energy") or 0.8),
            mood=float(raw.get("mood") or 0.0),
            curiosity=float(raw.get("curiosity") or 0.3),
            study=float(raw.get("study", 1.0)),
            last_interaction=float(raw.get("last_interaction") or 0),
            turns_today=int(raw.get("turns_today") or 0),
            day=str(raw.get("day") or ""))

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.state.to_dict(),
                                            ensure_ascii=False),
                                 encoding="utf-8")
        except OSError:
            pass

    # ---- 时间流逝 ----
    def relax(self) -> None:
        """按真实时间恢复精力/好奇心，跨天重置计数。"""
        now = self.now()
        if not self.state.last_interaction:
            # 0 表示"从未交互"，不是"从 1970 年空闲到现在"。
            # 不特判的话，第一次 relax 会把精力从 0.8 直接回满（实测踩过）。
            self.state.last_interaction = now
            idle_minutes = 0.0
        else:
            idle_minutes = max(0.0, (now - self.state.last_interaction) / 60)
        idle_minutes = min(idle_minutes, 240)     # 上限 4 小时，别一次回满
        self.state.energy = _clamp(
            self.state.energy + idle_minutes * self.energy_recover_per_min)
        self.state.curiosity = _clamp(
            self.state.curiosity + idle_minutes * self.curiosity_recover_per_min)
        # 学习精力恢复更慢：一小时恢复 0.12，睡一夜（8h）才回满
        self.state.study = _clamp(self.state.study + idle_minutes * 0.002)
        self.state.mood += (0.0 - self.state.mood) * min(
            1.0, idle_minutes / 120)                 # 情绪缓慢回归中性
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if self.state.day != today:
            self.state.day = today
            self.state.turns_today = 0

    # ---- 事件 ----
    def on_message(self, *, addressed: bool, question: bool,
                   warmth: float = 0.0) -> None:
        self.relax()
        cost = self.energy_per_turn * (1.6 if addressed else 1.0)
        self.state.energy = _clamp(self.state.energy - cost)
        self.state.curiosity = _clamp(self.state.curiosity - 0.05)
        self.state.mood = _clamp(self.state.mood + warmth)
        self.state.last_interaction = self.now()
        self.state.turns_today += 1
        self._save()

    def can_study(self, threshold: float = 0.3) -> bool:
        """有精力学习吗？累的时候学不进去，跟人一样。"""
        return self.state.study >= threshold and self.state.energy >= 0.25

    def on_study(self, cost: float = 0.28) -> None:
        """学习一次：学习精力掉一块，普通精力也掉，好奇心被满足一部分。"""
        self.state.study = _clamp(self.state.study - cost)
        self.state.energy = _clamp(self.state.energy - 0.08)
        self.state.curiosity = _clamp(self.state.curiosity - 0.2)
        self.state.last_interaction = self.now()
        self._save()

    def on_spoke(self) -> None:
        """主动开口一次：说完了会累，好奇心也被满足掉一部分。

        这里**不调用 relax**：说话不该回血。之前调了 relax，空闲超过恢复上限时
        精力反而从 0.85 涨到 0.87（实测），变成"越说越有精神"。
        """
        self.state.energy = _clamp(self.state.energy - 0.06)
        self.state.curiosity = _clamp(self.state.curiosity - 0.35)
        self.state.last_interaction = self.now()
        self.state.turns_today += 1
        self._save()

    # ---- 策略 ----
    def decide(self, *, addressed: bool, question: bool,
               group: bool) -> tuple[str, str]:
        """返回 (动作, 理由)。状态差就敷衍，状态好才多说。"""
        self.relax()
        hour = int(time.strftime("%H", time.localtime(self.now())))
        night = hour >= 23 or hour < 7

        if not addressed and not question and group and self.state.energy < 0.35:
            return "ignore", f"精力 {self.state.energy:.2f}，群聊且没点名"
        if addressed and self.state.energy < 0.2:
            return "terse", f"精力 {self.state.energy:.2f}，但被点名"
        if night and self.state.energy < 0.5:
            return "terse", f"{hour} 点，精力 {self.state.energy:.2f}"
        if not addressed and group and self.state.curiosity < 0.4:
            return "ignore", f"好奇心 {self.state.curiosity:.2f}，不是找我"
        if (self.state.curiosity > 0.75 and self.state.energy > 0.6
                and not addressed):
            return "initiate", (f"好奇心 {self.state.curiosity:.2f}、"
                                f"精力 {self.state.energy:.2f}，想开口")
        return "reply", "正常回应"

    def style_hint(self, action: str) -> str:
        """把状态翻译成给模型的写作要求（不是让它演，而是收放）。"""
        if action == "terse":
            return ("（你现在精力不高：一两句、不加铺垫、不要展开。"
                    "可以不接梗。）")
        if action == "initiate":
            return "（这轮是你主动开口：短、有由头、别假装回应谁。）"
        if self.state.mood < -0.3:
            return "（你心情不好：话短、别撒娇、别讨好。）"
        return ""

    def snapshot(self) -> dict[str, Any]:
        return {**self.state.to_dict(),
                "hour": int(time.strftime("%H", time.localtime(self.now())))}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def decayed_warmth(text: str) -> float:
    """粗判这句话的温度，用来推动情绪。"""
    positive = ("谢谢", "厉害", "牛", "赞", "喜欢", "辛苦了", "好可爱")
    negative = ("垃圾", "废物", "滚", "闭嘴", "蠢", "笨")
    if any(word in text for word in negative):
        return -0.15
    if any(word in text for word in positive):
        return 0.08
    return 0.0
