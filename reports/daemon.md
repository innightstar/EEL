# 守护：bot 挂了重启，重启失败就报信

## 发生了什么

我跑主动开口实测时把 bot 进程杀了，之后没重启——现象是"不回话了"，
而且**没有任何提示**。要查只能翻日志猜：进程死了？桥断了？门控拦了？

## 三层结构

| 组件 | 职责 |
|---|---|
| bot | 干活（收到消息、调模型、回复） |
| **daemon** | 看 bot 活着没；挂了拉起；拉不起来就报信 |
| NapCat | 报信通道（QQ 私聊给 owner 2651208410） |

daemon 是**独立进程**。如果和 bot 同进程，bot 崩了 daemon 一起没——
"守护者与被守护者同生共死"等于没守护。

## "活着"怎么判定（两层）

1. 进程在（命令行匹配 `run_qq_bot`）
2. `/health` 通

第二层很重要：Python 进程可能活着但卡死，只看 PID 会漏。

`/health` 返回：

```json
{"ok": true, "uptime_s": 27.9, "handled": 0, "skipped": 0,
 "denied": 0, "gated": 0, "errors": []}
```

## 报信策略

| 参数 | 默认 | 为什么 |
|---|---|---|
| `max_restarts` | 3 | 偶尔抖一下不报，报了就是狼来了 |
| `quiet_after_alert_s` | 1800 | 机器坏了会一直坏，不设静默就是每分钟一条，最后你会屏蔽它 |
| `backoff_s` | 5/15/60 | 连续失败退避，别把 CPU 打满 |

报信内容：

```
[EEL] bot 起不来了。
连续失败 4 次，已重启 3 次。
最近错误：拉起返回失败
日志：runs/bot.err.log、runs/daemon.log
```

## 实测

**重启**（杀掉 bot）：

```
[03:14:57] [守护] bot 不在（第 1 次检查）
[03:14:57] [守护] 已 spawn bot
[03:14:57] [守护] restarted（失败计数 1）
[03:15:08] [守护] bot 恢复
[03:15:08] [守护] ok（失败计数 0）
```

**报信**（直接验通道）：

```
token 读到: True 长度 24
发送结果: True
```

你手机上会收到一条「[EEL] 守护通道连通性测试」——那条就是失败时的格式。

## 用法

```bash
python -u scripts/run_daemon.py                    # 真守（每 15s 检查）
python -u scripts/run_daemon.py --dry-run          # 只观察，不启动不报信
python -u scripts/run_daemon.py --max-restarts 1   # 更快触发报警
```

开机自启：`%APPDATA%\...\Startup\EEL-Bot-Daemon.cmd`（已装）。

手动启动 bot：`scripts/start_bot.ps1`（带健康检查与错误提示）。

## 踩到的坑

**daemon 阻塞在启动动作里。** 第一版调 `start_bot.ps1`，而脚本内部等 40s 健康检查——
daemon 被卡在整个等待里，期间既不 tick 也不报信。改成直接 `Popen` spawn，
启动成功与否交给下一个 tick 判断。

**失败计数没落盘。** 自增后有几个分支提前 `return`，漏了 `_save()`，
daemon 自己重启就忘了"已经失败几次"，永远到不了报信阈值。改成自增后立刻保存。

## 边界

- **报信依赖 NapCat**：NapCat 也挂了就发不出去。那时只能靠 `.log` 和 `/health`。
- **daemon 自己挂了没人管**：它没有第二个守护者。开机自启能兜住重启，但运行中挂掉不会自愈。
- **`kill_bot()` 会杀掉所有匹配的 bot 进程**，包括你手动开的另一个实例。
- **报信固定发给 2651208410**，写死在代码里，没做成配置。
