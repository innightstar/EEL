# 桌面操作：截图与鼠标键盘

## 为什么自己写

DSH 官方的计算机操作插件 `dsh-cua-bundle` 只支持 macOS（在本机安装返回
`unsupported-platform`），Windows 上没有任何现成能力。所以给 agent 一个
命令行工具 + 一个技能。

## 交付物

| 文件 | 作用 |
|---|---|
| `eel/desktop.py` | 实现：截图、窗口枚举、鼠标、键盘（ctypes 调 Win32） |
| `eel/desktop_cli.py` | 命令行 |
| `scripts/desktop.cmd` | **固定解释器入口**（见下） |
| `skills/eel-desktop/SKILL.md` | 给 agent 的用法与安全规矩 |

技能装了两处，确保 ACP 会话能看见：

- `<workspace>/.dsh/skills/eel-desktop`
- `<dshHome>/skills/eel-desktop`（rank 400，全局）

> 踩坑：ACP 会话的 skill 根不是任务目录，只放工作区那份时 agent 报
> `skill "eel-desktop" is unknown or no longer available`。

## 命令

```
scripts\desktop.cmd size                 # 2560x1440
scripts\desktop.cmd windows              # 12 个可见窗口（title/hwnd/x y w h）
scripts\desktop.cmd shot --out runs/a.png
scripts\desktop.cmd focus --title "记事本"
scripts\desktop.cmd move  --x 800 --y 400
scripts\desktop.cmd click --x 800 --y 400 --count 2
scripts\desktop.cmd drag  --x 100 --y 100 --x2 400 --y2 300
scripts\desktop.cmd scroll --amount 3
scripts\desktop.cmd type --text "你好"
scripts\desktop.cmd key  --combo "ctrl+s"
```

全部支持 `--dry-run`；每次调用写 `runs/desktop.log`。

## 三个必须踩过的坑

**1. DPI 不一致会让坐标整体偏移。**
不做 DPI 感知时 `GetSystemMetrics` 返回逻辑像素（2048×1152），而截图是物理像素
（2560×1440）。同一个"屏幕尺寸"两处不一致，agent 按图坐标点就会点到别处。
修法：启动时 `SetProcessDpiAwareness(2)`。

**2. 多屏截图与点击坐标是两个坐标系。**
`ImageGrab.grab(all_screens=True)` 得到 6400×2434，而 `SetCursorPos` 只用主屏坐标。
默认改成**只截主屏**，`--all-screens` 保留但标注"坐标会不一致"。

**3. `.cmd` 必须 CRLF，注释用 ASCII。**
LF 换行的批处理会被 cmd 误解析——中文注释被当成命令执行，报
`'）。' is not recognized as an internal or external command`。

**4. 别让 agent 自己找 python。**
它第一次调 `python -m eel.desktop shot` 命中了没装 Pillow 的解释器，
报"缺少 Pillow"，于是自己改用 PowerShell 抓屏。
`scripts/desktop.cmd` 把解释器钉死成 DSH 运行时的 python。

## 实测

```
问：用 eel-desktop 技能：scripts\desktop.cmd 截图，然后用 read_image 看图，
    告诉我屏幕最前面是什么、分辨率多少。

答：最前面的窗口是 VALORANT（无畏契约），分辨率为 2560×1440。
    「最前面」的判断依据：我没有直接读前台句柄，靠两条证据推断——
    窗口枚举里 VALORANT 的坐标是 x0 y0 w2560 h1440，正好铺满主屏；
    截的是主屏全屏，图里没有任务栏、没有其他窗口压在上面。
    分辨率：size 输出 [2560,1440]，shot 返回 width/height 2560/1440，
    读图工具也报 2560x1440，三处一致。
```

它用了工具、读了图，并且**区分"我推断"和"我验证"**——这符合 L0 的不变量。

## 已验证 / 未验证

| 能力 | 状态 |
|---|---|
| `size` / `windows` | ✅ 真机跑通 |
| `shot`（主屏） | ✅ 2560×1440，agent 用 `read_image` 真看过 |
| `move` | ✅ 真机移动成功 |
| `key` | ✅ 真发过 `shift`（无副作用），SendInput 通路通 |
| `type` | ⚠️ 只做了 dry-run；真输入未测（避免打断正在进行的游戏） |
| `click` / `drag` | ⚠️ 只做了 dry-run；同上 |

未测不代表不能用——是**没在活动窗口上真点过**，第一次真用时应该先
`--dry-run` 再小步执行。

## 安全边界

- 只做屏幕与输入，**不读剪贴板、不读控件内容、不抓进程内存**。
- 全部审计：`runs/desktop.log` 记录时间、动作、坐标、结果。
- 技能里写死了禁区：登录界面、密码框、支付页、UAC。
- 没有"看屏幕就自动操作"的闭环——每次动作都要 agent 显式发一条命令。

## 风险（说清楚）

1. **它能看见屏幕上的任何东西**，包括聊天窗口、密码管理器界面（只要在屏幕上）。
   截图存到 `runs/*.png`，不会外发，但**磁盘上就是明文图片**。
2. **它能点任何地方**。审计日志只能事后追，不能事前拦。
3. **UAC / 安全桌面**它会失败——这是系统保护，不是缺陷。
4. 若 agent 被诱导（提示注入），这套能力等于"本机图形界面的操作权"。
   建议：只在可信会话里开，敏感操作前人工确认。
