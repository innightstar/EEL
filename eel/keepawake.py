"""阻止系统休眠：让 24/7 的服务真的 24/7。

## 为什么需要它

电源计划里"交流电 2 小时后待机"会让整台机器睡着。对聊天机器人来说，
睡着不是"慢"，是**消息直接丢失**——NapCat 收不到，QQ 也不会重放群消息。

## 为什么还要应用层兜底

只改电源计划在多数机器上够用，但遇到过这些情况：

- 某些驱动/厂商工具会把超时改回去；
- 系统更新后电源计划被重置；
- 部分平台在"看起来空闲"时仍会进低功耗状态。

`SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` 让进程告诉系统
"我在干活，别睡"。它只影响**系统电源状态**，不影响显示器关闭。

## 边界

- 不能阻止用户手动合盖/关机，也不能阻止断电。
- 不申请 `ES_DISPLAY_REQUIRED`：屏幕该黑就黑，省电且不刺眼。
- 非 Windows 平台是空实现（服务端通常本来就不睡）。
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from dataclasses import dataclass, field

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

IS_WINDOWS = sys.platform == "win32"


def _set_state(flags: int) -> bool:
    if not IS_WINDOWS:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        return bool(kernel32.SetThreadExecutionState(flags))
    except (AttributeError, OSError):
        return False


@dataclass
class KeepAwake:
    """后台线程定期续期，进程退出后系统恢复自动休眠。"""

    refresh_s: int = 60
    log: object = print
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None
    active: bool = False

    def _loop(self) -> None:
        while not self._stop.wait(self.refresh_s):
            _set_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)

    def start(self) -> bool:
        if not IS_WINDOWS:
            self.log("[防休眠] 非 Windows，跳过")
            return False
        # 每 60 秒续一次：这个标志是"当前线程"的，线程退出即失效
        _set_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="eel-keepawake")
        self._thread.start()
        self.active = True
        self.log("[防休眠] 已开启（系统不会因空闲进入待机）")
        return True

    def stop(self) -> None:
        self._stop.set()
        if IS_WINDOWS:
            _set_state(ES_CONTINUOUS)      # 清掉标志，恢复正常电源策略
        self.active = False
        self.log("[防休眠] 已关闭")
