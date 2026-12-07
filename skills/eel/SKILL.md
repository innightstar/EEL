---
name: eel
description: 资产进化层（EEL）。把任务经验变成可执行、可验收、可回退的资产；批量跑任务、看执行状态、出报告、归档。当用户说"跑任务/继续跑/看看进度/出个报告/归档"时使用。
---

# EEL — 资产进化层

## 这个 skill 是什么

EEL 把"任务怎么做的"从一段记忆变成**可执行资产**：一条流 = 工具 + 读写句柄 +
后置条件 + 出处。因此它可以被消融检验、被计成本、被回退。

它跟你现在这层平台的分工：

```
DeepSeek 模型   ←  决策（选哪条路）
DSH harness     ←  拉起会话、跑工具、隔离
EEL             ←  资产：把"怎么做"固化下来，跨会话复用
```

**EEL 不调度模型，它是被调度的一方。** 这个 skill 就是调它的口子。

## 什么时候用

| 用户说 | 意图 |
|---|---|
| "把剩下的任务跑完" / "继续" | `run`（默认 resume，不重跑已完成的） |
| "现在什么情况" / "进度" | `status` |
| "出个报告" / "汇总一下" | `report` |
| "归档" | `archive` |

## 怎么调

```bash
# 工具箱由域侧注入（框架不内置任何具体工具）
TB="skills.xlsx_tools:skill_toolbox"

python -m eel.cli run    --tasks tasks/stage1.jsonl --limit 4 --resume --toolbox "$TB"
python -m eel.cli status --tasks tasks/stage1.jsonl
python -m eel.cli report --tasks tasks/stage1.jsonl
```

`--toolbox` 不写也能跑 `status` / `report`（它们只读结果），
但 `run` 必须给——否则会明确报错，不会偷偷用默认工具。

或者走软入口（推荐给 agent）：

```python
from eel.softentry import handle
plan = handle({"intent": "把剩下的任务跑完", "limit": 4})
print(plan.summary)      # 一句话结论
print(plan.to_dict())    # 结构化数据，可继续推理
```

## 返回什么

`Plan`：`ok` / `summary`（一句话）/ `data`（结构化）。
**不是日志文本**——上层可以据此决定下一步，而不是把一段输出贴给用户。

## 每个任务会经过什么

```
任务定义 → 校验（字段/done 可解析）→ 沙箱（拷入输入，与外界隔离）
        → 看门狗（步数/面积/时间/无进展/重复失败）
        → 单步超时（specs/timeouts.json，模型可请求覆盖但有界）
        → 五态之一：done / refused / failed / abandoned / archived
        → 失败入 runs/stage1/failures.jsonl
```

## 边界（别指望它做这些）

- **不接 DSH 的内部 API**：它是本机 Python 脚本，靠 CLI / Python 调用。
- **不会自动扩大任务族**：目前只有 `xlsx-report` 一族有工具与基准。
- **不会替你判断任务做得好不好**：验收靠冻结基准逐格对照，
  没有基准的任务它只能判 `done/failed`（按声明的 `done` 表达式）。
- **归档产出的是候选路线，不入库**：还要过验收。

## 失败时先看哪里

1. `runs/stage1/failures.jsonl` —— 卡住的原因分布（`no_progress` 最多说明路线在打转）
2. `reports/stage1.md` —— 逐任务状态与备注
3. `runs/stage1/<task>/a000/` —— 那个任务的实际产物
