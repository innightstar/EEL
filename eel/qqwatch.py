"""盯着 QQ 在不在线。

## 为什么单独做

2026-12-13 那次：QQ 从早上 08:06 掉线，直到第二天晚上才发现，**掉了 36 小时**。
bot 进程活着、`/health` 正常、三个哨兵都报 ok——没有任何一层看"消息进得来吗"。

## 判断链

```
NapCat get_status.online == true   → ok
连续 N 次 false                    → 尝试重启 NapCat（WebUI /api/Process/Restart）
重启后仍 false                     → 报警
```

## 报警通道的悖论

最自然的报警方式是用 QQ 发消息——但 QQ 掉线时这条通道是死的。
所以必须**降级到本地通道**：桌面弹窗 + `runs/ALERT.log`。QQ 能发就发，发不出去就弹窗。

## 三个哨兵要步调一致

重启和报警都受 Redis 里的共享键约束（`qq:restarts` / `qq:last_alert`），
否则三个哨兵会同时重启三次 NapCat。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class QQWatchConfig:
    offline_after: int = 3          # 连续几次探测失败算掉线
    interval_s: int = 300           # 探测间隔
    restart_limit: int = 2          # 掉线期间最多自动重启几次
    restart_window_s: int = 3600    # 重启计数窗口
    alert_cooldown_s: int = 3600    # 报警冷却

    def to_dict(self) -> dict[str, Any]:
        return {"offline_after": self.offline_after,
                "interval_s": self.interval_s,
                "restart_limit": self.restart_limit,
                "alert_cooldown_s": self.alert_cooldown_s}


RESTART_KEY = "qq:restarts"
ALERT_KEY = "qq:last_alert"
SINCE_KEY = "qq:offline_since"
LEADER_KEY = "qq:leader"


@dataclass
class QQWatch:
    """纯逻辑 + 注入副作用，方便测试。"""

    config: QQWatchConfig
    store: Any                       # 与 sentinel 同一个 Store 协议
    probe: Callable[[], bool | None]   # True 在线 / False 离线 / None 查不到
    restart: Callable[[], bool]
    notify: Callable[[str], bool]      # QQ 通道
    fallback: Callable[[str], bool]    # 本地通道（弹窗/文件）
    log: Callable[[str], None] = print
    now: Callable[[], float] = time.time
    state_path: Path | None = None
    id: str = "qq"
    _streak: int = 0
    _last_probe_at: float = 0.0

    # ---- 状态 ----
    def _load(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        self._streak = int(raw.get("streak") or 0)
        self._last_probe_at = float(raw.get("last_probe_at") or 0)

    def _save(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(
                {"streak": self._streak,
                 "last_probe_at": self._last_probe_at},
                ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def __post_init__(self) -> None:
        self._load()

    def due(self) -> bool:
        return self.now() - self._last_probe_at >= self.config.interval_s

    # ---- 计数与锁 ----
    def _restarts(self) -> int:
        return int(self.store.get(RESTART_KEY) or 0)

    def _bump_restarts(self) -> int:
        count = self._restarts() + 1
        self.store.set_ex(RESTART_KEY, str(count), self.config.restart_window_s)
        return count

    def _leadership(self) -> bool:
        holder = self.store.get(LEADER_KEY)
        if holder == self.id:
            self.store.set_ex(LEADER_KEY, self.id, 120)
            return True
        if holder:
            return False
        return bool(self.store.set_nx_ex(LEADER_KEY, self.id, 120))

    # ---- 一个周期 ----
    def tick(self) -> str:
        if not self.due():
            return "skip"
        self._last_probe_at = self.now()
        online = self.probe()

        if online is None:
            self._save()
            return "unknown"          # 查不到不算掉线，别误报

        if online:
            if self._streak:
                self.log(f"[QQ] 恢复在线（之前连续 {self._streak} 次离线）")
            self._streak = 0
            self.store.delete(SINCE_KEY)
            self._save()
            return "ok"

        self._streak += 1
        self._save()
        if self._streak < self.config.offline_after:
            return f"offline({self._streak}/{self.config.offline_after})"

        self.store.set_ex(SINCE_KEY, str(self.now()), 86400)

        if self.config.restart_limit and self._restarts() >= self.config.restart_limit:
            return self._alert("重启次数已用完")

        if not self._leadership():
            return "offline-no-leader"

        if self.restart():
            count = self._bump_restarts()
            self.log(f"[QQ] 已自动重启 NapCat（窗口内第 {count} 次）")
            self._streak = 0
            self._save()
            return "restarted"

        return self._alert("重启失败")

    def _alert(self, reason: str) -> str:
        last = float(self.store.get(ALERT_KEY) or 0)
        if last and self.now() - last < self.config.alert_cooldown_s:
            return "alert-quiet"
        text = (f"[EEL] QQ 掉线了。\n"
                f"原因：{reason}\n"
                f"连续 {self._streak} 次探测到离线，"
                f"已自动重启 {self._restarts()} 次。\n"
                f"处理：去 {Path('D:/NapCat/cache/qrcode.png')} 扫码，"
                f"或打开 http://127.0.0.1:6099/webui 登录。")
        sent = False
        try:
            sent = bool(self.notify(text))
        except Exception as exc:
            self.log(f"[QQ] QQ 通道报警失败：{exc}")
        if not sent:
            try:
                self.fallback(text)
            except Exception as exc:
                self.log(f"[QQ] 本地通道也失败：{exc}")
        self.store.set_ex(ALERT_KEY, str(self.now()),
                          self.config.alert_cooldown_s)
        self.log(f"[QQ] 已报警（{reason}，QQ通道={'通' if sent else '不通'}）")
        return "alerted" if sent else "alert-fallback"
