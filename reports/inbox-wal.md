# NapCat → Agent 增量灾备（inbox WAL）

## 需求

“NapCat 到 Agent 中间加一个增量备份，等 Agent 的记忆落盘之后，清空这里的容灾备份。”

之前的保障只覆盖了“已经处理完”的状态：

- `gate-history.json`：群聊上下文的写穿
- `~/.dsh/sessions/...`：ACP 会话（DSH 自己写）
- L3 记忆：内存落盘后才有

**缺口**：消息已经到达 bot、但 Agent 还没处理完（或刚发出去、记忆还没写）时进程被杀的窗口。
NapCat 不会重发这条（OneBot 上报是一次性的）。

## 设计

新模块 `eel/inbox_wal.py`（JSONL，追加写 + fsync）：

```
消息到达
  → WAL.append(key, event)   # 原始事件先写盘，fsync 后才继续
  → Bot._handle(event)       # Agent 处理；session.say 里同步做记忆抽取/落盘
  → WAL.ack(key)             # 处理成功才确认
  → 所有 key 都 ack 后文件清空
```

- `key = "<message_type>:<peer>:<message_id>"`
- 文件：`runs/qq-bot/inbox-wal.jsonl`
- 只备份 `post_type=message` 且不是自己发的消息
- **失败的轮次不 ack**：reply 含“内部错误”或 `ok=False` 时保留，留待重启重试
- `[[不回]]`、被拒、重复等正常结束 → ack（没有需要落盘的 Agent 记忆）
- 线程安全（HTTP handler 可能并发），`ack` 用原子重写（临时文件 + `os.replace`）

## 启动重放

`run_qq_bot.py` 启动时、`serve_http` 之前：

```
[WAL] 重启恢复：N 条未落盘消息
[WAL] 重放 <key> → ok=... skipped=...
```

重放走 `bot.handle(event, replay=True)`（不会再次写 WAL）；
如果重放失败/内部错误则继续留着，下次重启再试。

## 实测

1. 手动往 `inbox-wal.jsonl` 塞一条“未授权用户”的未 ack 事件，杀掉 bot 等哨兵拉起：
   ```
   [WAL] 重启恢复：1 条未落盘消息
   [WAL] 重放 private:999999:999001 → ok=True skipped=not allowed
   ```
   WAL 文件随即清空。
2. 正常私聊「在吗」→ `[发送] #1 private ... len=3`，回复「在的。」送达 QQ，
   `inbox-wal.jsonl` 大小为 0。
3. 单元测试 `tests/test_inbox_wal.py`：
   - append → 调 Agent 前 WAL 已有这条
   - 成功后清空
   - 会话抛异常时保留备份
   - replay 后 ack
   - 非消息事件不备份、损坏行忽略
4. 全量 `1433 tests OK`

## 边界（没覆盖的）

- **bot 完全没运行时**（重启那几十秒）NapCat 上报失败的消息拿不到——这层在 bot 进程内部；
  OneBot HTTP 上报没有可靠的重试/离线队列
- `Bot.seen` 还是内存集合：重启后 NapCat 若重发旧 `message_id` 会重新处理一次
  （发送侧有 auto 查重 + 记忆去重兜底，但不是绝对）
- 记忆抽取失败进入 MemoryDebt 的欠账不算“已落盘”，但 WAL 这条已经 ack
  （欠账由 debt 机制自己重试，不在这层的语义里）
- 崩溃恰好发生在“回复已发出、还没 ack”时：重启会重放，靠 auto 查重避免重复发
