# 接入 QQ（OneBot）——实测记录

## 最终架构

```
QQ 私聊 2651208410 / 群 263735866
        ↓
NapCat 4.18.4（QQ 9.9.31，WinBoot 注入，bot 账号 242649208）
        ↓ OneBot v11 HTTP 上报（chunked）
run_qq_bot.py :8080（白名单 → 每 peer 一个常驻 ACP 会话）
        ↓ JSON-RPC over stdio
dsh --profile acp（常驻，多会话，无冷启动）
        ↓
回复 → NapCat HTTP API :3000 → QQ
```

## 安装位置（本机）

| 项 | 值 |
|---|---|
| NapCat | `D:\NapCat`（`launcher-user.bat` 启动，WinBoot 注入） |
| QQ | `D:\QQ`（9.9.31-49738，**文件未被修改**） |
| WebUI | `http://127.0.0.1:6099/webui?token=255dc1a396bf` |
| OneBot API | `http://127.0.0.1:3000` |
| 上报地址 | `http://127.0.0.1:8080/` |
| bot 账号 | 242649208 |
| 白名单 | `specs/qq-allowlist.json`：私聊 2651208410、群 263735866 |

## 启动顺序

```powershell
# 1. NapCat（拉起 QQ 并注入）
cd D:\NapCat && .\launcher-user.bat

# 2. bot
python eel-replica/scripts/run_qq_bot.py --backend acp --host 0.0.0.0
```

`config/webui.json` 里 `autoLoginAccount: "242649208"` 已设置，重启**不需要再扫码**。

## 五个坑（都踩过，都有解）

### 1. NapCat 官方发布没了

`NapNeko/NapCatQQ` 于 **2026-11-10 停止维护并清空**，仓库还在但 releases 为 0。
用社区归档 fork `vb2250158/NapCatQQ` 的 `NapCat.Shell.Windows.OneKey.zip`，
**sha256 与 API 给的 digest 一致**（`64e798c5…`）才解压使用。

### 2. GitHub 走 VPN 反而更慢

实测：直连 211 KB/s → 5.1 MB/s（续传时），走 SOCKS 代理 214 KB/s 且更不稳。
**下载不要走代理**；只有 `github.com` HTML 与 API 需要代理。

### 3. `-q` 快速登录不生效

`launcher-user.bat -q 242649208` 的 `-q` 被 `NapCatWinBootMain.exe` 丢弃
（日志里 `Boot Command: "D:\QQ\QQ.exe" --enable-logging` 没有它）。
正解：在 `config/webui.json` 设 `autoLoginAccount`，NapCat 自己快速登录。

### 4. WebUI 的 API 签名伪造不了

`Authorization` 里是 HMAC 签名的凭证（`secretKey` 每次启动随机），
不能手搓。改配置就走**改文件 + 重启**，别跟 WebUI 认证较劲。

### 5. `Transfer-Encoding: chunked`（最隐蔽）

NapCat 的上报**没有 `content-length`**，用 chunked 分块。
第一版只按 `content-length` 读，于是每条上报都是空 body，bot 当心跳丢掉。
**现象：QQ 里有「接收」记录，bot 毫无反应。**

修法：先看 `Transfer-Encoding`，是 chunked 就逐块读。
回归测试 `tests/test_http_chunked.py` 手工构造 chunked 请求钉住它。

## 排查方法（这次唯一有效的手段）

给 bot 加访问日志，一行区分三种故障：

```
[上报] 127.0.0.1:57192 167B te=chunked {"post_type": "message", ...}
[处理] ok=True skipped=- reply='...'
```

| 现象 | 病灶 |
|---|---|
| 没有 `[上报]` | NapCat 没触发上报（客户端配置/端口） |
| `[上报] ... 0B` | 请求体没读出来（chunked！） |
| `skipped=not allowed` | 白名单拦截 |
| `ok=False` | 回复发送失败（看 NapCat 端 retcode） |

## 性能

| 后端 | 首轮 | 后续 | 说明 |
|---|---|---|---|
| `acp`（常驻） | 0.6s | 1.4–4.8s | 默认；会话在进程内，记得上文 |
| `dsh`（每轮起进程） | 3.0s | 3.2s | 靠 `--session-id` 接磁盘会话 |
| `eel`（单次模型） | ~1s | ~1s | 无工具 |

## 边界

- **NapCat 有版本兼容警告**：`PacketBackend 不支持 9.9.31-49738`，靠 Major 兜底。
  功能可用，但升级 QQ 前先确认 NapCat 是否跟上。
- **权限默认拒绝**：`session/request_permission` 里没有 allow 选项时一律 cancelled。
- **单条超时 300s**：超时会 `session/cancel`，不会挂死。
