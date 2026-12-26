# 开机自启修复：一个启动器管全部

## 之前关机后起不来的原因

| 组件 | 之前开机为什么没起来 |
|---|---|
| bot | 没有任何自启；指望哨兵拉起，但哨兵也没起来 |
| 哨兵 | Startup 里的 `EEL-Bot-Sentinels.cmd` 把 `cd /d "%~dp0"` 指向了 Startup 目录，找不到 `scripts\run_sentinel.py` |
| NapCat | 没有自启；Run 注册表启动的是普通 QQ（未注入 NapCat），3000 端口不存在 |
| Redis | `EEL-Redis.cmd` 只起 6379 从库；master 6380 与两个 sentinel（26379/26380）不在自启里 |

## 现在：一个启动器按顺序拉起全部

`scripts/boot_eel.ps1`（由 Startup 的 `EEL-Boot.cmd` 启动）：

```
1) start_redis.ps1    → 6380 master、6379 replica、26379/26380 两个 sentinel（各自 idempotent）
2) start_napcat.ps1   → 3000 不在或未在线：杀掉普通 QQ，用 D:\NapCat\launcher-user.bat 拉起注入版
                          用 OneBot /get_status 验证 online（读 onebot11_*.json 的 token）
3) sentinels          → s1/s2/s3 谁不在补谁（命令行匹配 --id），带 sentinel-addrs + qq-watch + keep-awake
4) bot                → 等卫生检查；60s 仍不健康就直接调 start_bot.ps1 兜底
```

日志：`runs/boot-eel.log`；NapCat 启动日志 `runs/napcat-start.log`；
Redis 启动日志 `D:\Redis\autostart.log`。

## 同步修复的参数漂移

- `start_bot.ps1` 与 `run_daemon.bot_command` 加上了
  `--initiative on --initiative-prob 0.03 --initiative-idle 180 --initiative-cooldown 900
   --explore on --explore-interval 120 --explore-idle 60 --explore-per-hour 2 --review on`，
  并把 hot 后端改为 `--hot-sentinel 127.0.0.1:26379,127.0.0.1:26380`
  （之前哨兵重启 bot 会静默把 initiative 关掉）
- `start_sentinels.cmd` 补上 `--qq-watch on --qq-interval 300 --keep-awake on`

## 健康检查的坑

`boot_eel.ps1` 一开始用 `python -c '...json...'` 做 health 检查，Windows PowerShell 5.1
会把单引号参数里的双引号剥掉，Python 收到 `d.get(ok)` → SyntaxError，于是**永远判定不健康**，
还把 bot 反复重启了一次。
改为独立脚本 `scripts/healthcheck.py`（exit 0/1/2，`--json` 输出指标），PowerShell 只做
`& $py $check`，不再传内嵌引号的 -c。

## 实测

- 启动 `EEL-Boot.cmd`：`boot start → redis/napcat step done → sentinel 都已在 → boot done: healthy`
- 停掉 bot：约 80s 后哨兵拉起新 bot，命令行能看到新的全部参数，`/health` ok
- 重复跑 boot_eel：全 skip，不重复起进程
- NapCat：TCP 3000 + `get_status.online=true` 作为就绪判据；已在线时 skip

## Startup 现状（2026-12-27 已移除 EEL 自启）

- 已把 `Startup\EEL-Boot.cmd` 移出 Startup，备份在
  `runs/autostart-backup-20261227/EEL-Boot.cmd`；当前没有 EEL 开机自启。
- 当前正在运行的 bot / 哨兵 / NapCat / Redis / RVC 不受影响，直到重启；
  重启后需要手动运行 `scripts/boot_eel.ps1` 才会再起来。
- 本地麦克风另外关掉了：`start_bot.ps1` 和 `run_daemon.bot_command` 现在都是
  `--mic off`，本机 bot 当前也以 `--mic off` 运行；QQ 文字/语音回复不受影响。
- QQNT 的普通 QQ 自启仍在注册表 Run；它只会开普通 QQ，不会拉起 NapCat / 机器人 /
  麦克风。若连普通 QQ 也不要开机自启，要另行禁用 QQNT 的 Run 项。
- 恢复 EEL 开机自启：把备份的 `EEL-Boot.cmd` 复制回 Startup 文件夹。

旧的 `EEL-Redis.cmd` / `EEL-Bot-Sentinels.cmd` 已移除。

## 仍需注意

- 开机自启只在**用户登录后**触发（Startup 目录），不是无人值守服务
- NapCat 自动登录依赖 `config\webui.json` 的 `autoLoginAccount=242649208`；掉登录时要扫码
- 若 NapCat 180 秒内没 online，`start_napcat.ps1` 返回 1；boot_eel 仍会继续，哨兵的 qq-watch 会再尝试
