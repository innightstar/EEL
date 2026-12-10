"""守护逻辑：bot 挂了重启，重启也失败就报信。

## 三层

| 组件 | 职责 |
|---|---|
| bot | 干活 |
| **daemon** | 看 bot 活着没；挂了就拉起；拉不起来就通知 |
| NapCat | 通知的通道（QQ 私聊给 owner） |

## 为什么 daemon 要独立进程

如果 daemon 和 bot 在同一个进程里，bot 崩了 daemon 也一起没了——
"守护者与被守护者同生共死"等于没守护。

## 报信策略

连续失败到阈值才报，并且**报一次之后进入静默期**（默认 30 分钟）。
理由：机器坏了会一直坏，不设静默期就是每分钟一条垃圾消息，
最后你会把它屏蔽——真出事时反而看不到。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class SupervisorConfig:
    check_interval_s: int = 15
    max_restarts: int = 3          # 连续失败几次就报信
    quiet_after_alert_s: int = 1800
    backoff_s: tuple[int, ...] = (5, 15, 60)

    def backoff(self, attempt: int) -> int:
        if not self.backoff_s:
            return self.check_interval_s
        return self.backoff_s[min(attempt, len(self.backoff_s) - 1)]


@dataclass
class SupervisorState:
    consecutive_failures: int = 0
    last_alert_at: float = 0.0
    restarts: int = 0
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"consecutive_failures": self.consecutive_failures,
                "last_alert_at": self.last_alert_at,
                "restarts": self.restarts,
                "last_error": self.last_error}


@dataclass
class Supervisor:
    """纯逻辑：决策与副作用分开，方便测试。"""

    config: SupervisorConfig
    is_alive: Callable[[], bool]
    start: Callable[[], bool]
    notify: Callable[[str], bool]
    log: Callable[[str], None] = print
    now: Callable[[], float] = time.time
    state_path: Path | None = None
    state: SupervisorState = field(default_factory=SupervisorState)

    def __post_init__(self) -> None:
        if self.state_path is not None:
            self._load()

    # ---- 状态落盘：daemon 自己重启也不忘"已经失败过几次" ----
    def _load(self) -> None:
        path = self.state_path
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        self.state = SupervisorState(
            consecutive_failures=int(raw.get("consecutive_failures") or 0),
            last_alert_at=float(raw.get("last_alert_at") or 0),
            restarts=int(raw.get("restarts") or 0),
            last_error=str(raw.get("last_error") or ""))

    def _save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(self.state.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8")

    # ---- 一个检查周期 ----
    def tick(self) -> str:
        """返回本周期做了什么：ok / restarted / alerted / gave-up。"""
        if self.is_alive():
            if self.state.consecutive_failures:
                self.log("[守护] bot 恢复")
            self.state.consecutive_failures = 0
            self._save()
            return "ok"

        self.state.consecutive_failures += 1
        # 立刻落盘：后面有多个分支会提前 return，漏存会让 daemon 重启后
        # 忘记"已经失败过几次"，于是永远到不了报信阈值。
        self._save()
        self.log(f"[守护] bot 不在（第 {self.state.consecutive_failures} 次检查）")

        if self.state.consecutive_failures <= self.config.max_restarts:
            started = self.start()
            self.state.restarts += 1
            self._save()
            if started:
                self.log("[守护] 已尝试拉起")
                return "restarted"
            self.state.last_error = "拉起返回失败"
            self._save()

        return self.maybe_alert()

    def maybe_alert(self) -> str:
        """连续失败超过阈值才报，且受静默期约束。"""
        if self.state.consecutive_failures <= self.config.max_restarts:
            return "gave-up"
        now = self.now()
        if now - self.state.last_alert_at < self.config.quiet_after_alert_s:
            return "quiet"
        text = (f"[EEL] bot 起不来了。\n"
                f"连续失败 {self.state.consecutive_failures} 次，"
                f"已重启 {self.state.restarts} 次。\n"
                f"最近错误：{self.state.last_error or '（无）'}\n"
                f"日志：runs/bot.err.log、runs/daemon.log")
        ok = self.notify(text)
        self.state.last_alert_at = now
        self._save()
        self.log(f"[守护] 报信{'成功' if ok else '失败'}")
        return "alerted" if ok else "alert-failed"

    def note_error(self, message: str) -> None:
        self.state.last_error = message[:300]
        self._save()
