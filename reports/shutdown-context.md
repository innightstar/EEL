# 关机/进程结束时上下文落盘

## 之前的问题

群聊上下文（`Gate.history`，最近 24 条）只在内存里：

- 重启/关机后**群聊上下文清零**，Agent 又要"从零接话"
- 上次机器重启到 19:46 之后，群聊记录全没了
- 之前只在 `KeyboardInterrupt` 里打统计，**没有把任何内存状态写盘**
- 而且 Windows 关机往往是直接杀进程，`atexit` 不保证执行

## 修法：写穿 + 退出时兜底

### 1. `Gate`（`eel/gate.py`）

- 新字段 `history_path`
- `__post_init__` 启动时从 `gate-history.json` 加载（最多 24 条）
- `remember()` 每次追加后**立刻写盘**（写穿）——即使进程被强杀、系统关机，上下文也不丢
- `save()` 失败只忽略（上下文是缓存，不是真相）

### 2. `run_qq_bot.py`

- `Gate(..., history_path=data_dir / "gate-history.json")`
- 启动打印：`群聊上下文：载入 N 条（…gate-history.json）`
- 退出处理新增：
  - `atexit` 注册 `_flush_state()`（保存 gate history、behaviour 状态）
  - 监听 `SIGINT` / `SIGTERM` / `SIGBREAK`，收到后落盘再退出
  - `KeyboardInterrupt` 分支同样先 `_flush_state()` 再打统计

### 3. 已经在写盘、不需要额外动作的

- L3 记忆（JSONL 追加）、L2 热记忆（Redis）
- 设定（persona）、自画像（self.json）、行为状态（behavior.json）、反馈（feedback.jsonl）
- ACP 会话本身由 DSH 持久化（resume）
- 群聊门控决策（group-decisions.jsonl）

## 实测

`runs/qq-bot/gate-history.json`：

```json
[
"小林：今天好热"
]
```

重启后启动日志：

```
群聊上下文：载入 1 条（...\runs\qq-bot\gate-history.json）
```

`/health` → `{ok: True, errors: []}`。

## 测试

`tests/test_gate_persist.py`（6 个）：
- remember 即写盘
- 新 Gate 加载历史
- 上限 24 条、损坏文件被忽略
- 无 history_path 时纯内存
- 加载后再 save 不丢

`1424 tests OK`

## 范围限制

- 只落了**群聊上下文**（gate.history）和 behaviour；其他状态本来就是写穿的
- gate.history 上限 24 条、每次给 Agent 12 条——只是"最近上下文"，不是完整群史
- **哨兵/Redis/NapCat 的开机自启动还没修**（前面提过：Startup 里 sentinel 的路径错了、NapCat/Redis 6380+26379×2 不在自启里）
