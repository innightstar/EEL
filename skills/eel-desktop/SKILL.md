---
name: eel-desktop
description: 在这台 Windows 机器上截图、看窗口、移动鼠标、点击、输入文字、按快捷键。需要"看屏幕"或"操作图形界面"时用。所有操作都写审计日志，支持 --dry-run。
---

# 桌面操作（Windows）

**统一入口**（不要直接 `python -m eel.desktop`，可能命中没装 Pillow 的解释器）：

```
eel-replica\scripts\desktop.cmd <命令> [参数]
```

每条命令输出 JSON：

```json
{"ok": true, "detail": "已保存 runs/shot.png（2560x1440）", "data": {...}}
```

## 先看再动

```
scripts\desktop.cmd size        # 屏幕尺寸（已做 DPI 对齐，和截图一致）
scripts\desktop.cmd windows     # 可见窗口：title / hwnd / x y w h
scripts\desktop.cmd shot --out runs/shot.png
```

截图后**必须真的看图**（`read_image`）再决定点哪里，不要凭坐标猜。

注意：`windows` 会列到屏幕外的窗口（坐标是负的或超出屏幕）。那些不在当前屏上，
不要点它们——先 `focus` 或直接忽略。

## 找窗口再操作

```
scripts\desktop.cmd focus --title "记事本"
```

`focus` 可能返回 `ok=false`（Windows 前台锁）。这时改为点任务栏或点窗口内坐标。

## 鼠标

```
scripts\desktop.cmd move   --x 800 --y 400
scripts\desktop.cmd click  --x 800 --y 400 [--button left|right|middle] [--count 2]
scripts\desktop.cmd drag   --x 100 --y 100 --x2 400 --y2 300
scripts\desktop.cmd scroll --amount 3      # 正数向下
```

坐标会被钳到屏幕内，但**钳位不等于点对了**——点完再截一张确认。

## 键盘

```
scripts\desktop.cmd type --text "你好，这是测试"
scripts\desktop.cmd key  --combo "ctrl+s"
```

`type` 走 Unicode 注入，中文可用，不依赖输入法。

## 安全规矩

1. **先 `--dry-run`**，确认动作和坐标再执行。
2. **不要碰**：登录界面、密码框、支付页面、系统设置、UAC 弹窗。
3. 每个动作都写 `runs/desktop.log`，出问题先查它。
4. 一次只做一步：点完先截图确认，再做下一步。
5. 不确定就停下来问人，别连续盲点。

## 已知限制

- 截图默认只截**主屏**；`--all-screens` 会拼多屏，那时坐标和点击不一致，慎用。
- `SetForegroundWindow` 受前台锁限制，可能失败。
- UAC / 安全桌面上的输入会被系统拦掉。
- 没有"读剪贴板""读控件内容"的能力，只能靠截图 + 视觉判断。
