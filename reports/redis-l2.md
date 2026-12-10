# L2 热记忆：接入 Redis

## 现在的三级（EEL 口径）

| 级 | 位置 | 存什么 | 生命周期 |
|---|---|---|---|
| **L1 瞬时** | 模型上下文 | 系统提示 + 最近 k 轮全文 + 引用行 | 每次调用重建 |
| **L2 短期** | **Redis**（`127.0.0.1:6379`） | 每轮热引用：问句摘要 / 成败 / 耗时 / L3 指针 | TTL 1 小时 |
| **L3 长期** | 磁盘 `Workspace` | 完整交换记录 + lineage | 永久、只追加 |

一句话：**L2 只放"够用来回忆"的东西，全文永远在 L3。**

## 安装与启动（本机，已就位）

| 项 | 值 |
|---|---|
| 服务端 | `D:\Redis\redis-server.exe`（redis-windows 8.12.2，msys2 构建） |
| 配置 | `D:\Redis\redis.conf` |
| 客户端 | `pip install redis` → 8.2.0 |
| 端口 | `127.0.0.1:6379` + `[::1]:6379` |

启动（**必须用相对配置路径 + 工作目录**）：

```powershell
Start-Process -FilePath "D:\Redis\redis-server.exe" -ArgumentList "redis.conf" `
              -WorkingDirectory "D:\Redis" -WindowStyle Hidden
```

为什么要这样：msys2 版把参数当 POSIX 路径解析，
`D:\Redis\redis.conf` 会变成 `/Redis/D:\Redis\redis.conf` 然后报
`Fatal error, can't open config file`。用相对文件名 + cwd 就正常。

验证：

```powershell
D:\Redis\redis-cli.exe -h 127.0.0.1 -p 6379 ping     # PONG
```

## 代码接入点

| 位置 | 作用 |
|---|---|
| `eel/chatmem.py::RedisHot` | L2 实现（`set ex=ttl` / `get` / `keys(pattern)` / `drop`） |
| `eel/chatmem.py::make_hot` | 后端选择：`auto` → Redis 可用就用 Redis，否则落 `FileHot` |
| `eel/chatmem.py::redis_available` | 探测：连不上返回 False，**不抛异常** |
| `eel/acpclient.py::AcpBackedChat` | `say()` 后同时写 L3（全文）和 L2（热引用） |
| `scripts/run_qq_bot.py --hot-backend` | `auto` / `redis` / `file` |

## 实测

```
$ python eel-replica/scripts/run_qq_bot.py --backend acp --send never --hot-backend auto
L2 热记忆：redis（Redis 可用时自动用 Redis）

# 发一条消息后
L2 条数: 1
  exchange:private-2651208410-0001 -> {'ask': '只回答两个字：收到', 'ok': True,
                                      'seconds': 1.14, 'ref': 'exchange/...'}
TTL(秒): 3595
```

TieredMemory 也验过：5 轮 → L2 里 5 个 `turn-*` 键，L1 只剩 4 行、184 tokens
（全文 230），逐轮降级成引用行。

## 两个踩到的坑（都已修）

### 1. `KEYS probe:` 在 Redis 里是精确匹配

Redis 的 `KEYS` 是 glob，不给 `*` 就只匹配字面量。我们的语义是"前缀"，
所以 `keys("probe:")` 返回空——补 `*` 才对：

```python
glob = pattern
if not any(ch in glob for ch in "*?["):
    glob += "*"
```

### 2. `FileHot.keys()` 签名没跟上

加 pattern 参数时只改了 Redis 那份，文件版还是无参 → `TypeError`。
两份实现必须同签名，否则"能跑但换后端就崩"。

## 降级行为（刻意设计）

`make_hot(backend="auto")` 在 Redis 不可用时**自动落到文件**，不报错。
理由：记忆层不该让整个机器人起不来；退化的只是跨进程共享，
对话本身照常。

要强制只用 Redis（Redis 挂了就启动失败）：`--hot-backend redis`。

## 测试

```
811 tests OK
其中 tests/test_redis.py：
  有 Redis 时跑 6 个真连测试（put/get/TTL/keys/TieredMemory 写 L2）
  没 Redis 时整类 skip（不让 CI 变红）
```
