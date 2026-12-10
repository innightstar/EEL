"""主动发起话题：随机噪声 + 剂量控制。

## 为什么不能只加概率

"每轮有 5% 概率说话"会得到两种坏结果：

1. **扎堆**：连着三条都触发，像刷屏；
2. **打断**：人类正聊得起劲，它插一句。

所以噪声必须有剂量：

| 约束 | 作用 |
|---|---|
| `probability` | 单个机会的触发概率（很小，默认 0.03） |
| `min_idle_s` | 群里安静够久才算"机会"——不等同于插话 |
| `cooldown_s` | 两次主动之间的最小间隔 |
| `max_per_day` | 每天上限，防止越滚越多 |
| `quiet_hours` | 深夜不主动 |

## 由头（seed）

"随机"不等于"随便"。每次主动要挑一个由头：

- `recent`  最近聊天里的一个片段
- `memory`  记忆里的一个事实/偏好
- `time`    时间（"这么晚还没睡"）
- `curiosity` 对群里正在做的事的好奇

由头决定它说什么，避免"在吗"这种空洞开场。

## 诚实

主动说话时必须表明是它自己开的口，不能假装回应谁——
否则就是在制造"有人在跟你说话"的错觉。
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SEEDS = ("recent", "memory", "time", "curiosity")

PROMPT = """你想在群里主动开个话题（没人问你，是你自己想说的）。

由头（{seed}）：
{seed_text}

最近的群聊：
{context}

要求：
1. **一两句话**，像随口一说，不要长篇。
2. 不要假装在回应某个人，不要用"刚才你说"这类措辞。
3. 可以由着由头延伸，但不要硬转成提问或推销。
4. 如果这个由头实在没什么好说的，就只回一个词：算了
"""


@dataclass
class InitiativeConfig:
    probability: float = 0.03
    min_idle_s: int = 180
    cooldown_s: int = 900
    max_per_day: int = 6
    quiet_hours: tuple[int, int] = (0, 8)      # [0, 8) 不主动
    window_s: int = 60                          # 每隔多久算一次"机会"

    def to_dict(self) -> dict[str, Any]:
        return {"probability": self.probability, "min_idle_s": self.min_idle_s,
                "cooldown_s": self.cooldown_s, "max_per_day": self.max_per_day,
                "quiet_hours": list(self.quiet_hours),
                "window_s": self.window_s}


@dataclass
class State:
    """落盘状态：今天说了几次、上次什么时候、上次说了什么。"""

    day: str = ""
    count_today: int = 0
    last_fired_at: float = 0.0
    last_text: str = ""

    @classmethod
    def load(cls, path: Path) -> "State":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return cls()
        return cls(day=str(raw.get("day") or ""),
                   count_today=int(raw.get("count_today") or 0),
                   last_fired_at=float(raw.get("last_fired_at") or 0),
                   last_text=str(raw.get("last_text") or ""))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"day": self.day,
                                    "count_today": self.count_today,
                                    "last_fired_at": self.last_fired_at,
                                    "last_text": self.last_text},
                                   ensure_ascii=False, indent=2),
                        encoding="utf-8")

    def roll_day(self, today: str) -> None:
        if self.day != today:
            self.day = today
            self.count_today = 0


@dataclass
class Decision:
    fire: bool
    reason: str
    seed: str = ""
    seed_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"fire": self.fire, "reason": self.reason, "seed": self.seed}


def _in_quiet_hours(hour: int, quiet: tuple[int, int]) -> bool:
    start, end = quiet
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end      # 跨午夜


def pick_seed(rng: random.Random, recent: list[str],
              memories: list[str]) -> tuple[str, str]:
    """挑一个由头。空的东西不挑——宁可这次不触发。"""
    pool: list[tuple[str, str]] = []
    if memories:
        pool.append(("memory", rng.choice(memories)))
    if recent:
        pool.append(("recent", rng.choice(recent[-6:])))
    pool.append(("time", ""))
    pool.append(("curiosity", ""))
    return rng.choice(pool)


def decide(config: InitiativeConfig, state: State, now: float,
           last_activity: float, recent: list[str],
           memories: list[str], rng: random.Random | None = None,
           today: str | None = None) -> Decision:
    """判断这次"机会"要不要开口。顺序固定：先便宜的门槛，再掷骰子。"""
    rng = rng or random.Random()
    today = today or time.strftime("%Y-%m-%d")
    state.roll_day(today)

    hour = int(time.strftime("%H", time.localtime(now)))
    if _in_quiet_hours(hour, config.quiet_hours):
        return Decision(False, f"{hour} 点在安静时段")

    if state.count_today >= config.max_per_day:
        return Decision(False, f"今天已说 {state.count_today} 次，达上限")

    since_fire = now - state.last_fired_at
    if state.last_fired_at and since_fire < config.cooldown_s:
        return Decision(False, f"冷却中（还剩 {int(config.cooldown_s - since_fire)}s）")

    idle = now - last_activity
    if idle < config.min_idle_s:
        return Decision(False, f"群里刚有人说话（{int(idle)}s 前），不插话")

    if rng.random() >= config.probability:
        return Decision(False, "概率未命中")

    seed, seed_text = pick_seed(rng, recent, memories)
    return Decision(True, "命中", seed, seed_text)


def build_prompt(decision: Decision, context: list[str]) -> str:
    seed_text = decision.seed_text or {
        "time": "现在的时间/日期",
        "curiosity": "群里最近在做什么（如果看不出来就换个说法）",
    }.get(decision.seed, "")
    return PROMPT.format(seed=decision.seed, seed_text=seed_text or "（无）",
                         context="\n".join(context[-6:]) or "（安静）")


def should_speak_now(text: str) -> bool:
    """模型说"算了"就不发——允许它临场放弃。"""
    cleaned = (text or "").strip()
    return bool(cleaned) and cleaned not in ("算了", "算了。", "不了")
