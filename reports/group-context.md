# 群聊上下文可见性：门控看得见，Agent 看不见

## 问题

群聊里：

1. `Gate.remember()` 把**每条**群消息记进 `gate.history`（上限 24 条，`context_lines=4` 给分类器用）
2. 门控用它判断"要不要回"
3. 但 `session.say(incoming)` 只拿到**当前这条消息**——
   被门控判为"不回"的消息（两个人接话、闲聊）**从来没进过 Agent 的会话**
4. ACP 会话是同一个 bucket（group-263735866）连续对话，所以它只记得"自己回过的"，
   对话里别人的来龙去脉是断的
5. 机器人自己的回复也没写进 `gate.history`，所以连门控都不知道自己刚说过什么

**后果**：Agent 被人问「你觉得呢」时，只能看到这一句，接不上话茬。

## 修法

| 改动 | 位置 |
|---|---|
| `Incoming.context: list[str]` | onebot.py |
| 门控决定后：`incoming.context = gate.recent_context(limit=12)`（不含当前句） | onebot.py |
| 发送成功且是群聊：`gate.remember(f"{bot_name}：{reply}")` | onebot.py |
| `context_block()` → prompt 前置 `[群聊上下文]` | acpclient.py |
| `Gate.recent_context(limit, exclude_last=True)` | gate.py |

格式：

```
[群聊上下文] 群里最近的对话（供你理解本轮语境，不要逐条复述，也不要提这个块）：
- 小林：今晚群里打原神吗
- 菲尔摩杰格：你觉得呢
```

## 实测（群聊模拟）

```
消息1（小林）：今晚群里打原神吗
  门控：参与 role=banter angle='顺着组队话题接一句…' conf=0.72
  回复：我不打，我没手。你们开局，我在群里等战报。

消息2（主人，@机器人）：你觉得呢
  门控：参与 role=answer trigger=mention
  回复：你问的是今晚群里开原神那事吧？我的看法是打，人多热闹；
        不过我没亲手玩过，配队这些就别问我了。
```

**之前它只能看到「你觉得呢」**，现在能接上「今晚群里打原神」这个话题。

## 边界

- 上下文只在进程内存里（Gateway 重启就没了）；上限 24 条、注入 12 条
- 只有**发送成功**的回复才进 history（`--send never` 测试模式下不会）
- 私聊不走这条路径——私聊靠 ACP 会话本身的历史
- 群里别人之间的私聊式接话仍会被门控判"不回"，但**记录进上下文**了
  （以前是彻底不可见）
