# 自主进化：把 EEL 的修改权交给对话 Agent

## 一句话

给对话 Agent 一个**受控通道**改 EEL：在副本里改 → 跑测试 → 全绿才落地 → 可回滚。

## 为什么不是直接给写权限

直接开放等于三重风险同时打开：

1. 它可以改测试让测试通过；
2. 它可以改 L0 设定，把自己的约束删掉；
3. 改坏了没有回滚点，下一轮对话就开始错。

## 三条硬边界

| 边界 | 规则 |
|---|---|
| **工作区** | agent 只写 `../eel-evolve/stage-<id>/eel-replica/` 的**副本**，永不直接碰活仓库 |
| **禁区** | `specs/eel-persona*.json`、`eel/persona.py`、`eel/evolve.py` 不可改——那是监管层的宪法与闸门本身 |
| **验收** | 测试不全绿就**不落地**；副本留着给人看；落地后记账本 |

允许改的范围是白名单：`eel/ scripts/ tests/ docs/ reports/` + 几个顶层文档 +
`specs/skills/`。**白名单而不是黑名单**——漏一项就少一个洞。

## 一次进化发生什么

```
用户：/evolve 在 eel/qqtext.py 里加 collapse_blank_lines(...)
   ↓ 建副本（不含 runs/ 内容与 __pycache__，但建空 runs/ 目录）
   ↓ 给 agent 开新 ACP 会话，cwd = 副本，只给目标与禁区
   ↓ agent 用工具改文件
   ↓ 边界检查（越界/禁区 → 整份作废）
   ↓ 跑全量测试（851 个，约 33s；失败重试一次）
   ↓ 全绿 → 拷回活仓库 + git commit
```

## 实测（第一次真进化）

```
用户：/evolve 在 eel/qqtext.py 里新增 collapse_blank_lines(text, max_blank=1)…

65s
reply：改了 2 个文件，测试全绿，已落地 commit c90d831
commit：c90d831 evolve: 在 eel/qqtext.py 里新增函数 collapse_blank_lines(…)
验证：eel/qqtext.py:34 def collapse_blank_lines(…)  ✅
      851 tests OK                                ✅
```

## 闸门自己出过两次错（都修了）

### 1. 副本缺 `runs/` 目录 → 误杀

有测试会往 `runs/_test` 写东西。副本里跳过 `runs/` 内容是对的（可能有几个 G），
但**目录必须存在**，否则测试报错，闸门把好改动杀掉。
修：拷完后 `mkdir runs/`。

### 2. 继承 `PYTHONIOENCODING` → 误杀

bot 进程带着 `PYTHONIOENCODING=utf-8` 起，闸门的测试子进程继承了它，
而某个测试按本地编码解码子进程输出，于是 8 个测试失败——**同一副本手工跑全绿**。
修：`_test_env()` 在跑验收前删掉 `PYTHONIOENCODING/PYTHONUTF8/PYTHONSTARTUP`。

这两条说明一件事：**闸门误杀比闸门漏放更伤**。人不会去查"为什么好改动被拒"，
只会觉得这机制不可用。所以验收要重试一次，连续两次失败才判死。

### 3. 副本建在仓库内部 → 边界检查失效

`git status` 会向上借用父仓库，把副本自己列成未跟踪文件。
修：副本放到仓库外的兄弟目录，并 `git init` 成独立仓。

## 账本

`../eel-evolve/ledger.jsonl`，每次变异一行：目标、改了哪些文件、测试是否通过、
重试次数、commit、是否落地。**失败样本也留着**——那是"这条路线不成立"的证据。

## 边界（这套机制不保证的）

- **不保证改对**，只保证"测试不变红"。测试没覆盖到的地方它能改坏。
- **不保证不越权**：它能读整个工作区（沙箱是 workspace-write），禁区只挡写入。
- **不是真自主**：现在由人发 `/evolve` 触发。让它自己决定何时进化，风险高一个量级，
  这版没做。
- **落地后要重启 bot 才生效**（Python 已 import 的模块不会热更新）。
