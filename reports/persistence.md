# 重启时的上下文与 Redis 持久化

## 问题拆开看

“重启时上下文和 Redis 都会爆掉”其实是三类状态：

| 状态 | 之前 | 重启后 | 现在 |
|---|---|---|---|
| 群聊近期上下文 `gate.history` | 只在内存 | 清零 | 每次 `remember()` 写穿 `gate-history.json`，启动时加载 |
| Redis L2 热记忆 | RDB only（`save 900 1`），AOF 关 | 最多丢 15 分钟；且 6380/哨兵不在自启 | **AOF 已开（everysec）** + 完整拓扑自启 |
| ACP 会话上下文 | DSH 自己写 `session.v4.jsonl.zstd` | 每轮结束后落盘；进程被杀时最后一轮可能丢 | 退出时先优雅关闭 ACP server 再走 |

## 一、群聊上下文：写穿（之前已做，这次确认）

`Gate.remember()` 每次追加后立刻写 `runs/qq-bot/gate-history.json`，
上限 100 条；启动加载，日志可见：

```
群聊上下文：载入 N 条（...\runs\qq-bot\gate-history.json）
```

加上 `--send auto`（上一轮改的），桥发出的回复也会写进上下文，
Agent 能看到自己刚说过什么。

## 二、Redis：开启 AOF

之前：

```
appendonly no
save 900 1     # 15 分钟才可能落一次，掉电/重启直接丢
```

现在（6380 master 与 6379 replica 都改，并 `CONFIG REWRITE` 写回配置）：

```
appendonly yes
appendfsync everysec
```

AOF 文件已生成：

```
D:\Redis\appendonlydir\appendonly.aof.1.base.rdb
D:\Redis\appendonlydir\appendonly.aof.1.incr.aof    # 持续追加
D:\Redis\replica\appendonlydir\...
```

崩溃/重启最多丢 1 秒的写入（原来 15 分钟）。
另外 6380、6379、26379、26380 的启动已由 `EEL-Boot.cmd → boot_eel.ps1 → start_redis.ps1` 负责。

## 三、ACP 会话

DSH 的会话文件在 `~/.dsh/sessions/.../session.v4.jsonl.zstd`，
每轮对话后会更新（已核实 private/group 会话文件的 mtime 跟随对话变化）。
`run_qq_bot.py` 的退出钩子里新增：先 `sessions.server.close()` 关掉 ACP 子进程，
再退出——给它机会把当前会话刷盘。

注意：**Windows 强制关机/断电不会给 Python 跑 `atexit`/信号处理的机会**，
所以真正的保障仍是写穿（gate）和 AOF（Redis）；退出钩子只是正常退出时更保险。

## 四、验证

- `CONFIG GET appendonly` → `yes`（6380/6379）
- AOF `incr.aof` 在 20:31 仍有写入（mtime 持续更新）
- Redis `dbsize=363`，`role=master`（6380）；6379 为其 slave
- 会话文件随对话更新
- `1426 tests OK`
- bot `pid=14824`，`send=auto`，`/health ok`；哨兵 s1/s2/s3 在跑

## 五、仍可能丢的

- 进程内正在生成中的那一轮（ACP 尚未输出完）如果被强杀，无法保存
- 100 条以外的更早群聊仍没有归档（后续可做群聊历史落盘 + 检索）
