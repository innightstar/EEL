"""本地通知：QQ 发不出去时的降级通道。

## 为什么需要

"QQ 掉线了"这条报警，用 QQ 发——发不出去。必须有一条不依赖 QQ 的通道。

## 三条降级

1. 桌面弹窗（Wscript.Shell.Popup，10 秒自动消失，不阻塞）
2. `runs/ALERT.log`（一定会写，机器上留痕）
3. 控制台（哨兵自己的 stdout）

弹窗用 Popup 而不是 MessageBox：daemon 里弹模态框会卡住整个循环，
等不到人点就永远停在那儿。
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path


def toast(text: str, title: str = "EEL", seconds: int = 15,
          log_path: Path | str = "runs/ALERT.log") -> bool:
    """桌面弹窗 + 落盘。任何一步失败都不抛，返回是否至少落了盘。"""
    wrote = False
    try:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{title}\t"
                     f"{text.replace(chr(10), ' | ')}\n")
        wrote = True
    except OSError:
        pass

    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$ws = New-Object -ComObject Wscript.Shell;"
        f"$ws.Popup('{_escape(text)}', {seconds}, '{title}', 48) | Out-Null"
    )
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden",
                          "-Command", script],
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError):
        pass
    return wrote


def _escape(text: str) -> str:
    return (text.replace("'", "''").replace("\r", " ").replace("\n", " ")
            .replace("\u2028", " ")[:500])
