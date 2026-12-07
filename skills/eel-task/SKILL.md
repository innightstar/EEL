---
name: eel-task
description: 用四层角色做一个新任务（监管/拆解/执行/校验），产出候选路线并归档。用户给的是"要做一件事"而不是"跑一批已定义任务"时用这个。主 Agent 只做监管，执行与校验必须派 subagent——协议由 eel-replica 的 crew_cli 强制。
whenToUse: 用户给一个新任务（做图、做表、改代码、调研），且希望这次经验被沉淀成可复用资产时。
metadata:
  version: stage1
---

# EEL 任务执行协议（四层角色）

## 一句话

**主 Agent 只当监管：拆解、派发、合并、验收。执行与校验必须由 subagent 完成，
而且校验者不能是执行者。** 协议由命令强制，不靠自觉。

## 为什么必须这样

上一次真实任务（22 轮 / 323 步）**主 Agent 从头干到尾**：没有拆解、没有 subagent、
没有校验。后果：

- 一个上下文吃到 100M cache-read；没有隔离，任何一步崩了都得从头想；
- "哪一步成了/废了"只能事后手写回忆，没有 trace → 学不到东西；
- 自己执行自己验收，反例永远是"没找到"。

## 三层协议（命令都在 `<workspace>` 根执行）

工作目录固定为 `eel-replica`，产物落在 `eel-replica/runs/crew/`。

### 第 1 步：监管层落需求与计划

先写两个 JSON（**这是主 Agent 的工作**）：

```json
// req.json
{"task_class": "ip_storyboard", "goal": "画莫凡半恶魔化分镜页",
 "acceptance": "四格齐全，Q1–Q5 可勾选", "constraints": ["不写上色"]}

// plan.json —— 每一块都必须能在一次上下文里做完
{"modules": [
  {"id": "m1", "goal": "从原著抽可视名词", "inputs": [],
   "outputs": ["nouns"], "acceptance": "≥5 个，且都能指出章节"},
  {"id": "m2", "goal": "出角色设定图", "inputs": ["run/m1"],
   "outputs": ["character_ref"], "acceptance": "常态与恶魔化并排"},
  {"id": "m3", "goal": "逐格生成分镜", "inputs": ["run/m2"],
   "outputs": ["page"], "acceptance": "与 character_ref 同一角色"}
]}
```

```bash
cd eel-replica && python -m eel.crew_cli --workspace ../runs-abs \
  plan --req ../req.json --plan ../plan.json --name 0001
```

它会落 `req/0001` 与 `plan/0001`，并打印**每一块的派发简报**。
空计划、缺验收判据、既无输入又无输出，一律拒绝。

### 第 2 步：执行层（每个子模块一个 subagent）

用 `subagent` 工具派发，**每个 subagent 只拿到自己那块的简报**（上一步打印的），
不要给它全量上下文。要求它交回两样东西：

1. **产物**（文件/图/数据）；
2. **子图**：它实际走了哪些步骤。

```json
// m1.json（subagent 交回）
{"result": {"nouns": ["白墓之宫", "铜门邪眼", "..."]},
 "steps": [
   {"id": "fetch", "tool": "web_fetch", "reads": ["workdir"], "writes": ["text"]},
   {"id": "extract", "tool": "write", "reads": ["text"], "writes": ["nouns"]}
 ]}
```

```bash
python -m eel.crew_cli submit --req 0001 --module m1 \
  --agent worker-m1 --graph ../m1.json
```

**强制点**：`--agent supervisor` 会被拒（主 Agent 不许冒充执行层）；
空子图被拒（"这次执行学不到东西"）；读不到的句柄被拒并指出是哪个。

### 第 3 步：校验层（另一个 subagent）

每块执行完，派**另一个** subagent 做对抗校验，只让它找反例：

```json
// m1.findings.json
{"breaks": true, "severity": "warn",
 "findings": ["「铜门邪眼」在原文是第 1366 章，但抽取的清单里没有章节号"]}
```

```bash
python -m eel.crew_cli check --module m1 --agent checker-m1 \
  --findings ../m1.findings.json
```

**强制点**：校验者不能是执行者，也不能是 supervisor（自己验自己等于没验）。

### 第 4 步：监管层合并

```bash
python -m eel.crew_cli merge --req 0001
```

- 缺任何一块的执行记录 → 拒绝合并，并列出缺哪几块；
- 合并只做**结构**校验（数据流闭包、写冲突、去重），产物是**候选路线**；
- 有块没过校验 → `verdict: unverified`；全过 → `ready-for-review`。

### 第 5 步：归档

```bash
python -m eel.crew_cli show --req 0001      # 追溯：req → plan → run → check → graph
```

归档目录建议：

```
eel-character/archive/<日期>-<任务名>/
  README.md        这次怎么跑的、哪步成了、哪步废了
  route.json       候选路线（P / flow / Q / why / invalid_when）
  artifacts/       产物
  failed/          失败样本（**不删**，它们是下一轮的输入）
```

## 让 subagent 交回子图的提示词模板

```
你只负责子模块 <id>：<goal>
你能读到的输入：<inputs>
你要产出：<outputs>
验收判据：<acceptance>

不要做别的模块的事，不要试图完成整个任务。
完成后用 JSON 交回：
{"result": {...}, "steps": [{"id","tool","reads","writes"}]}
```

## 常见错误

| 现象 | 原因 |
|---|---|
| `协议不符：主 agent 不许冒充执行层` | 想跳过 subagent，直接自己干 |
| `子图不成立：... 读取 'x'，既不是 external...` | 子图漏了产出 x 的步骤，或读错了句柄名 |
| `这些子模块没有执行记录：[m2]` | 少派了一块，或 subagent 没交子图 |
| `校验者不能是执行者` | 复用了执行者的名字 |

## 边界

- **不替你判断审美**：Q 里能机械判的写断言，判不了的标注"需人判断"。
- **合并产物不入库**：候选路线要过验收（`eel-batch` 的验收链路）。
- **subagent 由 harness 拉起**：本 skill 只定义协议与产物格式，不做调度。
