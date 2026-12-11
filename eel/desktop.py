"""Windows 桌面操作：截图、鼠标、键盘。

## 为什么自己写

DSH 官方的 `dsh-cua-bundle` 只支持 macOS（本机安装时返回
`unsupported-platform`），Windows 上没有任何现成能力。

## 能力

| 命令 | 作用 |
|---|---|
| `shot` | 截屏到文件（可指定区域） |
| `windows` | 列出可见窗口（标题 + 坐标），用来找目标 |
| `focus` | 把某个标题的窗口切到前台 |
| `move` / `click` / `drag` / `scroll` | 鼠标 |
| `type` / `key` | 键盘（Unicode 直接注入，中文可用） |

## 安全约束

1. 每次操作都写 `runs/desktop.log`：谁、什么时候、做了什么、坐标。
2. `--dry-run` 只打印不执行。
3. 坐标会被限制在屏幕范围内——不静默接受离谱值。
4. 不提供"读剪贴板""读密码框"这类能力。

## 已知不可靠的地方

- `SetForegroundWindow` 受 Windows 前台锁限制，可能失败（`focus` 返回 False）。
- 截图是全屏或区域，不是"某个窗口的内容"——被遮挡就是被遮挡。
- UAC 弹窗、安全桌面上的输入会被系统拦截，这不是 bug，是设计。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"

user32 = ctypes.windll.user32 if IS_WINDOWS else None
kernel32 = ctypes.windll.kernel32 if IS_WINDOWS else None


def _become_dpi_aware() -> None:
    """不做 DPI 感知时 GetSystemMetrics 返回逻辑像素（实测 2048x1152），
    而截图给的是物理像素（2560x1440）——两者混用会让点击坐标整体偏移。
    """
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


_become_dpi_aware()

MOUSEEVENTF = {
    "left": (0x0002, 0x0004),
    "right": (0x0008, 0x0010),
    "middle": (0x0020, 0x0040),
}

VK = {
    "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28,
    "left": 0x25, "right": 0x27, "ctrl": 0x11, "alt": 0x12, "shift": 0x10,
    "win": 0x5B, "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
    "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78,
    "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


@dataclass
class Action:
    ok: bool
    detail: str = ""
    data: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "detail": self.detail, "data": self.data}


class Audit:
    """每次操作落一条日志：出问题能追溯到底做了什么。"""

    def __init__(self, path: Path | str = "runs/desktop.log") -> None:
        self.path = Path(path)

    def write(self, action: str, detail: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{action}\t"
                         f"{detail}\n")
        except OSError:
            pass


def screen_size() -> tuple[int, int]:
    if not IS_WINDOWS:
        return (0, 0)
    return (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))


def clamp(x: int, y: int) -> tuple[int, int]:
    """坐标钳到屏幕内：宁可点到边缘，也不要 IPC 报错或点飞出屏幕。"""
    width, height = screen_size()
    if width <= 0 or height <= 0:
        return (max(0, x), max(0, y))
    return (min(max(0, x), width - 1), min(max(0, y), height - 1))


# ---------------- 截图 ----------------
def screenshot(out: Path | str, box: tuple[int, int, int, int] | None = None,
               all_screens: bool = False,
               dry_run: bool = False) -> Action:
    """默认只截**主屏**：点击坐标由 SetCursorPos 按主屏解释，
    截整块虚拟桌面会让 agent 按大图坐标点，位置全错（实测 6400 vs 2048）。
    """
    out = Path(out)
    if dry_run:
        return Action(True, f"[dry-run] 会截屏到 {out}")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    try:
        from PIL import ImageGrab

        image = ImageGrab.grab(bbox=box, all_screens=all_screens)
        out.parent.mkdir(parents=True, exist_ok=True)
        image.save(out)
        return Action(True, f"已保存 {out}（{image.width}x{image.height}）",
                      {"path": str(out), "width": image.width,
                       "height": image.height})
    except Exception as exc:
        return Action(False, f"截屏失败：{type(exc).__name__}: {exc}")


# ---------------- 窗口 ----------------
def list_windows(dry_run: bool = False) -> Action:
    if dry_run or not IS_WINDOWS:
        return Action(True, "[dry-run] 会列出窗口", [])
    items: list[dict[str, Any]] = []

    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        items.append({"title": buffer.value, "hwnd": int(hwnd),
                      "x": rect.left, "y": rect.top,
                      "w": rect.right - rect.left, "h": rect.bottom - rect.top})
        return True

    user32.EnumWindows(
        ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)(callback), 0)
    return Action(True, f"{len(items)} 个可见窗口", items)


def find_window(title_part: str) -> int:
    result = list_windows()
    if not isinstance(result.data, list):
        return 0
    needle = title_part.lower()
    for item in result.data:
        if needle in str(item.get("title", "")).lower():
            return int(item["hwnd"])
    return 0


def focus(title_part: str, dry_run: bool = False) -> Action:
    if dry_run:
        return Action(True, f"[dry-run] 会激活窗口 {title_part!r}")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    hwnd = find_window(title_part)
    if not hwnd:
        return Action(False, f"没找到标题含 {title_part!r} 的窗口")
    user32.ShowWindow(hwnd, 9)                 # SW_RESTORE
    ok = bool(user32.SetForegroundWindow(hwnd))
    return Action(ok, "已切到前台" if ok else
                  "SetForegroundWindow 被系统拒绝（前台锁）")


# ---------------- 鼠标 ----------------
def move(x: int, y: int, dry_run: bool = False) -> Action:
    x, y = clamp(x, y)
    if dry_run:
        return Action(True, f"[dry-run] 移动到 ({x},{y})")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    user32.SetCursorPos(x, y)
    return Action(True, f"已移动到 ({x},{y})", {"x": x, "y": y})


def _mouse_event(flags: int) -> None:
    user32.mouse_event(flags, 0, 0, 0, 0)


def click(x: int | None = None, y: int | None = None, button: str = "left",
          count: int = 1, dry_run: bool = False) -> Action:
    if x is not None and y is not None:
        moved = move(x, y, dry_run=dry_run)
        if not moved.ok:
            return moved
    down, up = MOUSEEVENTF.get(button, MOUSEEVENTF["left"])
    if dry_run:
        return Action(True, f"[dry-run] 会 {button} 击 {count} 次")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    for _ in range(max(1, count)):
        _mouse_event(down)
        _mouse_event(up)
        time.sleep(0.05)
    return Action(True, f"{button} 击 {count} 次")


def scroll(amount: int, dry_run: bool = False) -> Action:
    if dry_run:
        return Action(True, f"[dry-run] 会滚动 {amount}")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    user32.mouse_event(0x0800, 0, 0, int(amount * 120), 0)   # WHEEL
    return Action(True, f"滚动 {amount}")


def drag(x1: int, y1: int, x2: int, y2: int, dry_run: bool = False) -> Action:
    if dry_run:
        return Action(True, f"[dry-run] 会从 ({x1},{y1}) 拖到 ({x2},{y2})")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    move(x1, y1)
    _mouse_event(MOUSEEVENTF["left"][0])
    time.sleep(0.1)
    move(x2, y2)
    time.sleep(0.1)
    _mouse_event(MOUSEEVENTF["left"][1])
    return Action(True, f"已拖拽 ({x1},{y1}) → ({x2},{y2})")


# ---------------- 键盘 ----------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD),
                ("wParamH", wt.WORD)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _U)]


KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004


def _send_inputs(inputs: list[INPUT]) -> None:
    n = len(inputs)
    array = (INPUT * n)(*inputs)
    user32.SendInput(n, array, ctypes.sizeof(INPUT))


def _key_input(vk: int, up: bool) -> INPUT:
    item = INPUT()
    item.type = 1                              # INPUT_KEYBOARD
    item.ki = KEYBDINPUT(wVk=vk, wScan=0,
                         dwFlags=KEYEVENTF_KEYUP if up else 0)
    return item


def _unicode_input(char: str, up: bool) -> INPUT:
    item = INPUT()
    item.type = 1
    item.ki = KEYBDINPUT(wVk=0, wScan=ord(char),
                         dwFlags=KEYEVENTF_UNICODE |
                         (KEYEVENTF_KEYUP if up else 0))
    return item


def parse_key(combo: str) -> list[int]:
    """'ctrl+shift+s' → [0x11, 0x10, 0x53]。未知键抛 ValueError。"""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("空按键")
    keys: list[int] = []
    for part in parts:
        if part in VK:
            keys.append(VK[part])
        elif len(part) == 1:
            keys.append(ord(part.upper()))
        else:
            raise ValueError(f"不认识的键：{part}")
    return keys


def key(combo: str, dry_run: bool = False) -> Action:
    try:
        keys = parse_key(combo)
    except ValueError as exc:
        return Action(False, str(exc))
    if dry_run:
        return Action(True, f"[dry-run] 会按 {combo}")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    _send_inputs([_key_input(k, False) for k in keys])
    time.sleep(0.05)
    _send_inputs([_key_input(k, True) for k in reversed(keys)])
    return Action(True, f"已按 {combo}")


def type_text(text: str, dry_run: bool = False) -> Action:
    """按 Unicode 逐字注入：中文可用，不依赖输入法。"""
    if dry_run:
        return Action(True, f"[dry-run] 会输入 {text[:40]!r}")
    if not IS_WINDOWS:
        return Action(False, "非 Windows 平台不支持")
    inputs: list[INPUT] = []
    for char in text:
        if char == "\n":
            inputs.append(_key_input(VK["enter"], False))
            inputs.append(_key_input(VK["enter"], True))
            continue
        inputs.append(_unicode_input(char, False))
        inputs.append(_unicode_input(char, True))
    if inputs:
        _send_inputs(inputs)
    return Action(True, f"已输入 {len(text)} 个字符")


if __name__ == "__main__":
    from .desktop_cli import main

    sys.exit(main())
