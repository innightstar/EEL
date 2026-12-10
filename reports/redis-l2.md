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
| 开机自启 | 启动文件夹 `EEL-Redis.cmd` → `scripts/start_redis.ps1` |

### 手动启动（必须用相对配置路径 + 工作目录）

```powershell
Start-Process -FilePath "D:\Redis\redis-server.exe" -ArgumentList "redis.conf" `
              -WorkingDirectory "D:\Redis" -WindowStyle Hidden
```

为什么：msys2 版把参数当 POSIX 路径解析，`D:\Redis\redis.conf` 会变成
`/Redis/D:\Redis\redis.conf`，启动报 `Fatal error, can't open config file`。

### 开机自启怎么挂的（不需要管理员）

试过 `Register-ScheduledTask` / `schtasks` → **Access denied**（要管理员）。
改用**启动文件夹**，普通用户就能生效：

```
%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\EEL-Redis.cmd
  → powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden
      -File ...\eel-replica\scripts\start_redis.ps1
```

`start_redis.ps1` 是**幂等**的：先 PING，在跑就跳过；不在跑才启动，并等最多 6 秒确认。
日志写在 `D:\Redis\autostart.log`。

实测：

```
01:14:29 启动成功        ← 手动 Stop-Process 后跑脚本
01:14:42 已在运行，跳过   ← 幂等路径
01:14:51 启动成功        ← 再杀一次，从启动项冷启动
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

## 三个踩到的坑（都已修）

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

### 3. PowerShell 5.1 按 ANSI 读无 BOM 脚本

`start_redis.ps1` 里有中文注释+字符串，无 BOM 时 5.1 按 ANSI 解码，
中文变乱码导致引号不配对，报 `The string is missing the terminator`。
**写 .ps1 给 5.1 跑时存成 UTF-8 with BOM。**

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
