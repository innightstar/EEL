# stage1 怎么启动

## 一、EEL 接进 DSH 了吗

**没有。** 现状必须说清楚：

| 我们有的 | 是什么 | 能做什么 |
|---|---|---|
| `integrations/deepseek.py` | EEL → DeepSeek API | 模型当决策者（已跑通 8 轮闭环） |
| `scripts/*.py` | 普通 Python 脚本 | 直接在本机跑 |
| DSH 本地 HTTP（65114/63048） | 鉴权挡住 | 未接入 |
| DSH 的 ACP | 本机**未启用** | 未接入 |
| `subagent` / `workflow` 工具 | 模型面向 | **脚本调不到** |

也就是说：**EEL 现在是"在这台机器上跑的一批脚本"，不是 DSH 里的一个 agent/skill。**
所谓"单独起会话执行任务"，目前等价于**在一个新会话里让我执行一条命令**。

## 二、两个入口，一份实现

| 入口 | 形态 | 谁用 |
|---|---|---|
| `scripts/run_stage1.py` | 命令行 | 人 |
| `eel/softentry.py` + `skills/eel/SKILL.md` | **skill / 意图** | agent |

两者都落到 `eel/stage.py`，**不存在两套逻辑**。

软入口接受一句话：

```python
from eel.softentry import handle
plan = handle({"intent": "把剩下的任务跑完", "limit": 4,
               "toolbox_factory": skill_toolbox})
plan.summary    # 一句话结论
plan.to_dict()  # 结构化数据，可继续推理
```

意图解析是**确定性**的：先精确别名，再关键词回退（状态/报告/归档/跑），
都不中就报错并列可用值——**不猜**。

## 三、启动方式

```bash
# 1) 生成任务包（已有 6 个：干净 / 脏行 / 重复键 × 2）
python scripts/make_stage1_tasks.py

# 2) 跑
python scripts/run_stage1.py --tasks tasks/stage1.jsonl

# 3) 断了接着跑（跳过已完成的）
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --resume

# 4) 只跑前 N 个（试水）
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --limit 2
```

## 四、实测（6 个任务）

```
[1/6] rpt-clean-00  done  steps=5 area=646 0.26s
[2/6] rpt-clean-01  done  steps=5 area=646 0.01s
[3/6] rpt-dirty-00  done  steps=5 area=646 0.03s
[4/6] rpt-dirty-01  done  steps=5 area=646 0.02s
[5/6] rpt-dupes-00  done  steps=5 area=623 0.03s
[6/6] rpt-dupes-01  done  steps=5 area=623 0.01s

完成 6 个，用时 0.4s；状态 {'done': 6}
```

续跑实测：`--resume` → "跳过已完成的 6 个"，不重跑。

## 五、每个任务实际经过什么

```
任务定义（id / task_class / done / state.workdir）
  ↓ taskentry.parse        字段校验 + done 可解析 + 建沙箱 + 拷入输入
  ↓ watchdog               预算（步数/面积/时间/无进展/重复失败）
  ↓ Runner                 每步单步超时（specs/timeouts.json）
  ↓ 终局                    done / refused / failed / abandoned / archived
  ↓ 失败入库               runs/stage1/failures.jsonl
```

## 六、留下的痕迹

| 位置 | 内容 |
|---|---|
| `reports/stage1.jsonl` | 逐任务结果（只追加，续跑据此跳过） |
| `reports/stage1.md` | 汇总报告（**基于全量历史**，续跑不会清零） |
| `runs/stage1/<task>/a000/` | 每个任务的独立沙箱与产物 |
| `runs/stage1/failures.jsonl` | 失败样本（原因/步数/面积/trace） |

## 七、现在还缺的

1. **只有 report 一族**。chart / pro 需要各自的工具链与基准，pro 还要先过计划提案。
2. **任务包是生成的，不是真实任务**。真实任务的输入来自用户，这里只是三种数据形态。
3. **接进 DSH 需要 ACP 可用**，或至少拿到本地 HTTP 的鉴权令牌——目前都没有。
