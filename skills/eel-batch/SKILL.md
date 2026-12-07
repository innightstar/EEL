---
name: eel-batch
description: 批量跑已定义的任务、看进度、出报告、查失败原因。用户说"把剩下的跑完/继续/进度/报告/失败在哪"时用这个；它是批处理，不做拆解、不派 subagent（那是 eel-task）。
whenToUse: 任务清单已存在（tasks/*.jsonl），需要按批执行或查看执行结果时。
metadata:
  version: stage1
---

# EEL 批量执行

## 前提

任务清单已存在，每条是**最小的四要素**：

```json
{"id": "rpt-clean-00", "task_class": "xlsx-report",
 "done": "report exists", "state": {"workdir": "<绝对路径>"}}
```

没有就先生成：

```bash
python eel-replica/scripts/make_stage1_tasks.py
```

它会给每个任务目录同时写一份**冻结基准** `golden.json`（只读，之后不再重算）。

## 跑

```bash
python eel-replica/scripts/run_stage1.py --resume      # 跳过已完成的
python eel-replica/scripts/run_stage1.py --limit 4     # 只跑前 4 个
```

从任意目录都能调用（脚本自己定位仓库）。加 `--tasks <path>` 可换清单。

## 每个任务经过什么

```
任务定义 → 校验（字段 / done 可解析）→ 沙箱（拷入输入，与外界隔离）
        → 看门狗（步数 / 面积 / 时间 / 无进展 / 重复失败）
        → 单步超时（specs/timeouts.json，模型可请求覆盖但有界）
        → 五态之一：done / refused / failed / abandoned / archived
        → 独立验收（冻结基准逐格比）→ 失败入 failures.jsonl
```

**自述（status）与独立验收（accept）是两列**：`done` 只说明它认为做完了，
`accept` 才是逐格对照通过。报告里"未测"不会被算成通过。

## 看

```bash
cd eel-replica
python -m eel.cli status            # 一句话 + 状态分布 + 失败库
python -m eel.cli status --json     # 结构化，便于继续推理
python -m eel.cli report            # 写 reports/stage1.md 并打印路径
```

## 留下什么

| 位置 | 内容 |
|---|---|
| `eel-replica/reports/stage1.jsonl` | 逐任务结果（只追加，续跑据此跳过） |
| `eel-replica/reports/stage1.md` | 汇总（基于全量历史，续跑不清零） |
| `eel-replica/runs/stage1/<task>/a00N/` | 每个任务的沙箱与产物 |
| `eel-replica/runs/stage1/failures.jsonl` | 失败样本（原因/步数/面积/trace） |

## 失败时先看哪里

1. `failures.jsonl` 的**原因分布**：`no_progress` 多 = 路线在打转，不是任务难；
   `step_limit` 多 = 预算太紧或任务真的大；`time_limit` 多 = 单步超时设小了。
2. `reports/stage1.md` 的逐任务备注列。
3. 该任务的沙箱产物本身。

## 边界

- **只有 `xlsx-report` 一族**有冻结基准；别的族先补 spec 与基准，否则只能按
  `done` 表达式判，等于没验。
- **任务输入必须真实存在**（`state.workdir`），否则被 `refused`——这是设计。
- 它是批处理：**不拆解、不派 subagent**。要做一个新任务请用 `eel-task`。
