"""主动发起：把噪声接到 bot 上（默认关，先能观测再谈开启）。

这一层只做三件事：

1. **记账**：群里每条消息都更新"最后活动时间"和最近上下文；
2. **判断**：每 `window_s` 算一次机会（剂量控制都在 `initiative.decide`）；
3. **开口**：命中就建一个提示、走一次会话，**由桥发送**（不让 agent 自己发，
   避免重复回复那套问题）。

默认 `off`。开启也只是"允许"，真正的概率是 0.03/窗口，且要过冷却与日上限。
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .initiative import (
    Decision,
    InitiativeConfig,
    State,
    build_prompt,
    decide,
    should_speak_now,
)


@dataclass
class Ticker:
    """周期性判断"要不要主动开口"。"""

    config: InitiativeConfig
    state_path: Path
    chat_for: Callable[[str], Any]          # peer -> 会话
    send: Callable[[str, str], Any]         # (peer, text) -> 结果
    context_for: Callable[[str], list[str]]
    memory_for: Callable[[str], list[str]] | None = None
    groups: list[str] = field(default_factory=list)
    behaviour: Any = None       # 行为层：好奇心/精力决定要不要开口
    on_spoke: Any = None        # 真说出口后的回调（记自我活动）
    rng: random.Random = field(default_factory=lambda: random.Random())
    log: Callable[[str], None] = print
    dry_run: bool = False
    _last_activity: dict[str, float] = field(default_factory=dict)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def note_activity(self, peer: str) -> None:
        self._last_activity[peer] = time.time()

    def state(self) -> State:
        return State.load(self.state_path)

    def tick(self, peer: str, now: float | None = None) -> Decision:
        now = now or time.time()
        if self.behaviour is not None:
            # 状态差就不主动：累/心情坏/不好奇，比"随机"更像人
            energy = self.behaviour.state.energy
            curiosity = self.behaviour.state.curiosity
            if energy < 0.3:
                self.log(f"[主动] 不开口：精力 {energy:.2f} 太低")
                return Decision(False, f"精力 {energy:.2f} 太低")
            if curiosity < 0.5:
                self.log(f"[主动] 不开口：好奇心 {curiosity:.2f} 不够")
                return Decision(False, f"好奇心 {curiosity:.2f} 不够")
        state = self.state()
        decision = decide(self.config, state, now,
                          self._last_activity.get(peer, now - 10 ** 6),
                          self.context_for(peer),
                          (self.memory_for(peer) if self.memory_for else []),
                          rng=self.rng)
        if not decision.fire:
            self.log(f"[主动] 不开口：{decision.reason}")
            return decision

        prompt = build_prompt(decision, self.context_for(peer))
        try:
            session = self.chat_for(peer)
            result = session.say(prompt)
        except Exception as exc:
            self.log(f"[主动] 生成失败：{exc}")
            return Decision(False, f"生成失败：{exc}")

        text = str(getattr(result, "get", lambda *_: "")("reply") or "")
        if not should_speak_now(text):
            self.log("[主动] 模型自己放弃了（算了）")
            return Decision(False, "模型放弃")

        if not self.dry_run:
            try:
                self.send(peer, text)
            except Exception as exc:
                self.log(f"[主动] 发送失败：{exc}")
                return Decision(False, f"发送失败：{exc}")

        if self.on_spoke is not None:
            try:
                self.on_spoke(text)
            except Exception:
                pass
        if self.behaviour is not None:
            self.behaviour.on_spoke()
            self.log(f"[主动] 说完之后精力 "
                     f"{self.behaviour.state.energy:.2f}、好奇心 "
                     f"{self.behaviour.state.curiosity:.2f}")
        self.context_for(peer)
        state.count_today += 1
        state.last_fired_at = now
        state.last_text = text[:120]
        state.save(self.state_path)
        self.log(f"[主动] 开口（{decision.seed}，{state.count_today}/"
                 f"{self.config.max_per_day}）：{text[:80]}")
        return decision

    # ---- 后台循环 ----
    def start(self) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.wait(self.config.window_s):
                for peer in list(self.groups):
                    if self._stop.is_set():
                        return
                    try:
                        self.tick(peer)
                    except Exception as exc:
                        self.log(f"[主动] tick 异常：{exc}")

        self._thread = threading.Thread(target=loop, daemon=True,
                                        name="eel-initiative")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
