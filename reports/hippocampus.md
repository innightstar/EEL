# 海马体：把记忆收成一个独立器官

## 你说的分层，对照现状

| 层 | 你的说法 | 现在是谁 |
|---|---|---|
| **意识** | 决定想做什么 | 会话 Agent（ACP 会话） |
| **大脑** | 决定怎么做 | 行为层 / 门控 / 策略 / **海马体** |
| **执行器** | 真的去做 | 桌面 / 终端 / web 工具 |

缺的正是"大脑里那个管记忆的部件"——之前记忆是散装的：
Agent 知道 JSONL 路径、知道字段、知道怎么 grep。**那不是意识，是在让它替海马体干活。**

## 收口之后

```
Agent（意识）：我需要回忆「用户的项目名」「他讨厌的称呼方式」
   ↓ 只说需求，不说怎么找
海马体（器官）：检索 → 分需求返回 → 明确哪些没找到
   ↓
Agent：拿到条目，继续说话
```

## 两个接口

```bash
python -m eel.hippocampus_cli recall --scope private-2651208410 \
       --need "用户的项目名称" --need "他讨厌的称呼方式"

python -m eel.hippocampus_cli remember --scope ... \
       --kind fact --key "fact/…" --value "…"
```

可选：`--kinds fact,preference`、`--min-confidence 0.6`、`--limit 5`。

## 实测

```
[回忆]
关于「用户的项目名称」：
  - [entity] topic/名：用户的项目名为「夜航」 (conf 0.95)
  - [fact] fact/夜航技术栈：Rust：「夜航」项目使用 Rust 语言 (conf 0.95)
  - [fact] fact/夜航技术栈与部署位置：…部署在 D 盘 (conf 0.95)
  - [entity] topic/夜航：…使用 Rust 编写 (conf 0.95)
关于「他讨厌的称呼方式」：
  - [constraint] 可调范围仅限表达风格：… (conf 0.9)
```

**第二个需求召回得不准**——返回的是"可调范围"那条约束，不是"别叫主人叫鱼片"。
说明 FTS 对中文短查询还是弱（默认分词按字节切）。这是下一步要修的。

## 说明书也改了

原来注入给 Agent 的是"记忆文件在哪、怎么 grep、字段是什么"。
现在是：

> 你的长期记忆由独立工具承载（scope=…，共 N 条）。
> 想知道什么，就**说你要回忆什么**：`python -m eel.hippocampus_cli recall --need "…"`
> 返回会按需求分组，并明确哪些没找到——**没找到就是没有，不要编**。

关键变化：**不暴露 `.jsonl`、不暴露字段、不教 grep**。
测试里专门断言了"不能出现存储路径"——防止以后又改回去。

## 边界

- **只做了"回忆/记住"两个动作**：遗忘、整理、衰减还是内部流程，Agent 不能主动删/改
- **检索还是关键词为主**：中文分词弱，语义检索没上（要等标注集 + embedding）
- **"没找到"不等于"不存在"**：返回的是"记忆里没有相关条目"，不是"世界上没有"
- **写没有审批**：`remember` 直接写；该不该让意识有写权限，需要再想

## 文件

- [eel/hippocampus.py](../eel/hippocampus.py) — 器官本体
- [eel/hippocampus_cli.py](../eel/hippocampus_cli.py) — 工具入口
- [eel/memory.py](../eel/memory.py) — `describe_for_agent` 改成海马体契约
- [tests/test_hippocampus.py](../tests/test_hippocampus.py) — 13 个用例
