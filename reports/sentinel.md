# 哨兵：三节点仲裁

## 为什么单点 daemon 不够

daemon 自己也可能挂，而且**它一个人说了算**：

- 网络抖一下 → 判定 bot 死了 → 重启一个健康的 bot（误杀）；
- 它自己卡住 → 没人再看 bot。

## 结构

```
s1 ─┐
s2 ─┼─→ Redis（心跳 / 投票 / leader 锁 / 重启计数） ─→ 唯一的 bot
s3 ─┘
```

| 键 | 作用 | TTL |
|---|---|---|
| `sentinel:<id>:beat` | 我还活着 | 35s |
| `sentinel:<id>:vote` | 我看到 bot 下线了 | 30s |
| `sentinel:leader` | 谁有权重启（`SET NX EX`） | 30s |
| `sentinel:restarts` | 窗口内重启次数 | 300s |
| `sentinel:last_alert` | 报信冷却 | 1800s |

## 三个关键决定

**1. 多数派才动手。** 一票不算——单个哨兵的网络抖动不该杀掉健康的 bot。
`quorum=2`，三个都活着时需要 2 票。

**2. 锁只保护重启。** 三个哨兵同时 spawn 会起来三个 bot。
`SET NX EX` 保证只有一个拿到锁。

**3. 报信不需要锁。** 这是第一次实现漏掉的：只让 leader 报信的话，
leader 重启失败时其余哨兵**永远报不了警**。现在任何哨兵看到"预算耗尽"都能报，
靠共享的 `last_alert` 做节流。

**4. 降级。** 存活哨兵不足 quorum 时按"存活多数"算（只剩 1 个就是 1 票），
否则最后一个哨兵永远等不到仲裁。

## 实测

杀掉 bot 后：

```
s1: waiting-quorum(1/2)      ← 一票，不动手
s2: restarted                ← 拿到锁，执行重启
s3: quorum-no-leader         ← 够票但不是 leader，让位
```

Redis `sentinel:restarts = 1` —— **只重启一次**，没有三路同时 spawn。
40 秒后 bot 健康，`/health` 返回 `uptime_s=27.8`。

## 用法

```bash
# 三个节点（start_sentinels.cmd 开机自启已装）
python -u scripts/run_sentinel.py --id s1 --interval 10
python -u scripts/run_sentinel.py --id s2 --interval 10
python -u scripts/run_sentinel.py --id s3 --interval 10

python -u scripts/run_sentinel.py --id s1 --dry-run   # 只投票不动手
```

前置条件：**Redis 必须在**（哨兵靠它仲裁）。Redis 挂了哨兵会明确报错退出，
不会退化成单点自己乱来。

## 与 daemon 的关系

`scripts/run_daemon.py` 保留但**不再是常驻方案**：它是单点，适合临时手动跑。
常驻走三个哨兵。开机自启已从 `EEL-Bot-Daemon.cmd` 换成
`EEL-Bot-Sentinels.cmd`（三个进程）。

## 边界与没解决的事

- **Redis 是新的单点**：Redis 挂了三票机制停摆（哨兵会报错退出，bot 自己还在跑）。
  要彻底解决得上 Redis 主从或另选仲裁通道。
- **三个哨兵都在同一台机器**：断电、系统卡死、磁盘满——三个一起没了，
  和单点没区别。真隔离得跨机部署。
- **leader 锁靠 TTL 续期**：如果 leader 卡在 `restart()` 里超过 30s，
  锁会过期，另一个哨兵可能同时重启——极端情况会起两个 bot。
- **报信仍依赖 NapCat**：NapCat 也挂了就发不出去。
- **killed 检测依赖 `run_qq_bot` 命令行匹配**：改脚本名会失配。
