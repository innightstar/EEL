---
name: eel
description: 资产进化层（EEL）。把任务经验变成可执行、可验收、可回退的资产；批量跑任务、看执行状态、出报告、归档。当用户说"跑任务/继续跑/看看进度/出个报告/归档"时使用。
whenToUse: 用户要批量跑已准备的任务、问执行进度、要汇总报告、或说"归档/结束"某个任务时。
metadata:
  version: stage1
---

# EEL — 资产进化层

## 这个 skill 是什么

EEL 把"任务怎么做的"从一段记忆变成**可执行资产**：一条流 = 工具 + 读写句柄 +
后置条件 + 出处。因此它可以被消融检验、被计成本、被回退。

平台分层与分工：

```
DeepSeek 模型   ←  决策（选哪条路）
DSH harness     ←  拉起会话、跑工具、隔离
EEL             ←  资产：把"怎么做"固化下来，跨会话复用
```

**EEL 不调度模型，它是被调度的一方。** 这个 skill 就是调它的口子。

## 仓库在哪

技能目录是仓库里 `skills/eel` 的 junction。真正的代码在：

```
<workspace>/eel-replica
```

**下面的命令都假设 cwd = workspace 根**（也就是这个技能所在的上一层），
用脚本路径调用，不依赖 `cd`。若要用 `python -m eel.cli`，先 `cd eel-replica`。

## 什么时候用

| 用户说 | 意图 | 命令 |
|---|---|---|
| "把剩下的任务跑完" / "继续" | run | `python eel-replica/scripts/run_stage1.py --resume` |
| "只跑前几个" | run + limit | `... --limit 4` |
| "现在什么情况" / "进度" | status | `python -m eel.cli status`（需 cd） |
| "出个报告" / "汇总" | report | 同上 |
| "归档" | archive | 见下 |

`scripts/run_stage1.py` **默认就用仓库内的任务清单与结果文件**，
所以从任意目录调用都可以，不必传 `--tasks`。

## 两种调用方式

**A. 脚本（推荐，cwd 无关）**

```bash
python eel-replica/scripts/run_stage1.py --resume
python eel-replica/scripts/run_stage1.py --limit 4
```

**B. 意图入口（给 agent，返回结构化结果）**

```bash
cd eel-replica
python -m eel.cli run    --limit 4 --toolbox "skills.xlsx_tools:skill_toolbox"
python -m eel.cli status
python -m eel.cli report
python -m eel.cli status --json        # 结构化，便于继续推理
```

`--toolbox` 只有 `run` 需要（工具箱由域侧注入，框架不内置）。

## 每个任务会经过什么

```
任务定义 → 校验（字段 / done 可解析）→ 沙箱（拷入输入，与外界隔离）
        → 看门狗（步数 / 面积 / 时间 / 无进展 / 重复失败）
        → 单步超时（specs/timeouts.json，模型可请求覆盖但有界）
        → 五态之一：done / refused / failed / abandoned / archived
        → 失败入 runs/stage1/failures.jsonl
```

## 边界（别指望它做这些）

- **不接 DSH 内部 API**：它是本机 Python 脚本，靠命令行 / Python 调用。
- **只有 `xlsx-report` 一族**有工具与冻结基准；别的族要先补 spec 与基准。
- **不替你判断"做得好不好"**：验收靠冻结基准逐格对照；没有基准只能按
  任务声明的 `done` 表达式判 done/failed。
- **归档产出的是候选路线，不入库**：还要过验收。
- **不要用它跑没准备输入的任务**：任务清单里的 `state.workdir` 必须真实存在，
  否则会被 `refused`（这是设计，不是 bug）。

## 失败时先看哪里

1. `eel-replica/runs/stage1/failures.jsonl` —— 卡住的原因分布
   （`no_progress` 多说明路线在打转，不是任务难）
2. `eel-replica/reports/stage1.md` —— 逐任务状态与备注
3. `eel-replica/runs/stage1/<task>/a000/` —— 那个任务的实际产物

## 一件事先问清楚

跑之前确认任务清单存在：

```bash
ls eel-replica/tasks/stage1.jsonl     # 没有就先 python eel-replica/scripts/make_stage1_tasks.py
```
