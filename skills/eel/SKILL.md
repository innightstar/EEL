---
name: eel
description: 资产进化层（EEL）总入口。把任务经验变成可执行、可验收、可回退的资产。用户说"跑任务/继续/进度/报告/归档"走批量；用户给一个新任务要做，走 eel-task。
whenToUse: 需要判断"这次该用 EEL 的哪个能力"时先读这个；它只做路由与状态，不执行具体任务。
metadata:
  version: stage1
---

# EEL — 资产进化层（入口）

## 这是什么

EEL 把"任务怎么做的"从一段记忆变成**可执行资产**：一条流 = 工具 + 读写句柄 +
后置条件 + 出处。因此它可以被消融检验、被计成本、被回退。

平台分层：

```
DeepSeek 模型   ←  决策（选哪条路）
DSH harness     ←  拉起会话 / subagent、跑工具、隔离
EEL             ←  资产：把"怎么做"固化下来，跨会话复用
```

**EEL 不调度模型，它是被调度的一方。** 这些 skill 就是调它的口子。

## 路由：这次该用哪个

| 用户意图 | 用哪个 skill | 一句话 |
|---|---|---|
| "给我做一个任务" / 新任务要做 | **eel-task** | 四层角色：拆解 → subagent 执行 → 校验 → 合并 |
| "把剩下的跑完" / "进度" / "报告" | **eel-batch** | 批量任务的状态与产物 |
| "归档" | **eel-task** 的归档段 | 候选路线 + 失败样本留档 |

判断标准只有一条：**这次是"做一个新任务"，还是"跑一批已定义的任务"。**
前者要拆解与校验（eel-task），后者是批处理（eel-batch）。

## 仓库在哪

```
<workspace>/eel-replica
```

命令都从 **workspace 根**执行，用脚本路径调用，不依赖 `cd`。

## 先看状态（任何操作前都便宜）

```bash
python eel-replica/scripts/run_stage1.py --resume    # 会先打印跳过几个
```

或结构化：

```bash
cd eel-replica && python -m eel.cli status --json
```

## 边界（别指望 EEL 做这些）

- **不接 DSH 内部 API**：它是本机 Python 脚本 + skill 协议，不订阅 harness 事件。
- **只有 `xlsx-report` 一族**有冻结基准；别的族要先补 spec 与基准。
- **不替你判断"好不好看"**：验收是可判定断言的比对；审美类判断只能由人给。
- **归档产物是候选路线，不入库**：要过验收。

## 失败时先看哪里

1. `eel-replica/runs/*/failures.jsonl` —— 卡住的原因分布
2. `eel-replica/reports/stage1.md` —— 逐任务状态
3. `eel-replica/runs/crew/` —— 四层角色的产物链（req → plan → run → check → graph）
