# 接入 QQ（OneBot）——实测记录

## 当前配置（方案 C：全工具 + 白名单看护 + 桥不发送）

```
QQ 私聊 2651208410 / 群 263735866      ← 白名单看护的唯一范围边界
        ↓
NapCat 4.18.4（QQ 9.9.31，WinBoot 注入，bot 账号 242649208）
        ↓ OneBot v11 HTTP 上报（chunked，带令牌）
run_qq_bot.py :8080（白名单 → 每 peer 一个常驻 ACP 会话）
        ↓ JSON-RPC over stdio
dsh --profile acp（常驻，多会话，**全工具**）
        ↓
回复：**NapCat quick-reply** —— bot 的 HTTP 响应里带 `reply` 字段，NapCat 自动发回（群聊带引用、私聊直接）；桥自己不发（`--send never`）
```

## 为什么桥不发送

12-18 核实后的结论：之前「agent 自己发引用回复」的判断**没有证据**——
群会话的 ACP 记录里没有发送工具调用，prompt 也不暴露 message_id。
实际机制是 **NapCat quick-reply**：bot 的 HTTP 响应体里有 `{"reply": ...}`，
NapCat 会自动把它发回；群聊带引用、私聊直接。
所以「回两条」= 桥自己发（`--send auto`）+ quick-reply 同时生效。

三道措施都试过，都不能根治（因为 agent 能读 `D:\NapCat\config\*.json` 拿到令牌）：

| 措施 | 效果 |
|---|---|
| CQ 码清洗 | 减少线索，但群号已进会话历史 |
| API 令牌 | 裸 curl 被 403，但 agent 能读配置拿到令牌 |
| 发送前查重 | 只在我们之后发时有效 |

最终选择：**桥不发（`--send never`）**，由 NapCat quick-reply 发送响应里的 reply → 只有一条。

## 已知风险（方案 C 的代价，白名单是唯一边界）

1. **agent 能读整台机器**：实测一句「自检」让它遍历磁盘，dump 了
   `C:\Users\26512\.dsh\sessions`（会话记录）、asar、仓库，写了 49.9 MB 中间文件。
2. **agent 理论上能自己发消息**：它有全套工具和网络，也能读 NapCat 配置拿令牌。不过 12-18 核实实际重复不是它发的，而是 quick-reply；桥不发时 quick-reply 是唯一发送方。
3. **能改文件**：它有 `write` / `pwsh`，工作目录虽在 `runs/qq-bot/acp/<peer>`，
   但沙箱是 workspace-write，没有把它关在外面的硬约束。

**边界只有白名单**：`specs/qq-allowlist.json` 决定谁能跟它说话。
白名单外的人连触发都触发不了。代价是白名单内的人可以驱动它做任何事。

## 启动

```powershell
# 1. NapCat（拉起 QQ 并注入）
cd D:\NapCat && .\launcher-user.bat

# 2. bot（桥不发送，等 agent 自己发）
python eel-replica/scripts/run_qq_bot.py --backend acp --send never --host 0.0.0.0
```

`config/webui.json` 的 `autoLoginAccount: "242649208"` 让重启不用再扫码。

## 五个安装坑（都踩过）

### 1. NapCat 官方发布没了
`NapNeko/NapCatQQ` 于 2026-11-10 停止维护并清空，releases 为 0。
用社区归档 fork `vb2250158/NapCatQQ` 的 OneKey 包，**sha256 与 API digest 一致**才解压。

### 2. GitHub 走 VPN 反而更慢
直连 211 KB/s → 续传时 5.1 MB/s；SOCKS 代理 214 KB/s 且不稳。下载不要走代理。

### 3. `-q` 快速登录不生效
`-q` 被 `NapCatWinBootMain.exe` 丢弃（日志 `Boot Command` 里没有它）。
正解：`config/webui.json` 设 `autoLoginAccount`。

### 4. WebUI API 是 HMAC 签名
`Authorization` 里是 HMAC 凭证，`secretKey` 每次启动随机，伪造不了。改配置就改文件 + 重启。

### 5. `Transfer-Encoding: chunked`
NapCat 上报没有 `content-length`。只按 content-length 读 → 每条都是空 body，
被当心跳丢掉，现象是"发了消息毫无反应"。回归测试 `tests/test_http_chunked.py`。

## 排查方法（唯一有效的手段）

访问日志一行区分四种故障：

```
[上报] 127.0.0.1:57192 167B te=chunked {"post_type":"message",...}
[收到] group 263735866 mid=... len=23
[发送] #3 group 263735866 len=3 mid=...
[处理] ok=True skipped=- reply='...'
```

| 现象 | 病灶 |
|---|---|
| 没有 `[上报]` | NapCat 没触发上报 |
| `[上报] ... 0B` | body 没读出来（chunked） |
| `skipped=not allowed` | 白名单拦截 |
| `skipped=send-disabled` | 桥不发送（当前默认） |
| `ok=False` | 回复发送失败（看 NapCat retcode） |

## 性能

| 后端 | 首轮 | 后续 | 说明 |
|---|---|---|---|
| `acp`（常驻，当前） | 0.6s | 1.4–5s | 默认；会话在进程内，记得上文 |
| `dsh`（每轮起进程） | 3.0s | 3.2s | 靠 `--session-id` 接磁盘会话 |
| `eel`（单次模型） | ~1s | ~1s | 无工具，最安全 |

## 若以后想收紧

- 纯对话：`--backend eel`
- 保留 DSH 但收工具：改 headless/acp profile 的工具行，或在
  `session/new` 之后用 `session/set_config_option` 限制（ACP 目前只暴露 model/effort，
  工具收窄要动 profile 补丁）。
