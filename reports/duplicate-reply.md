# 为什么回两条：直接 + 引用

## 现象

12-18 20:52 群聊，用户「我又把他强化了」后：

```
20:52:55  242649208  强化了哪块？我这边还没试出差别。            ← 直接
20:52:56  242649208  [回复 1976246018] 强化了哪块？我这边还没试出差别。 ← 引用
```

几乎同时，同样的正文两条；一条直接、一条引用原消息。

## 根因：两条发送通道同时生效

1. **bridge** 在上一轮被改成了 `--send auto`，自己调 `send_group_msg` 发一条直接消息（`[发送] #1 ...`）
2. **NapCat 的 OneBot quick-reply**：OneBot 的事件上报协议允许在 **HTTP 响应的 JSON 里**
   返回快速操作。bot 的 `/` 响应体是 `{"ok": true, "reply": "<正文>", ...}`，
   NapCat 看到 `reply` 就自动发回——**群聊会带上引用回复**，私聊则直接发。

   （规范：[OneBot HTTP POST · 快速操作](https://raw.githubusercontent.com/botuniverse/onebot/471015484e6361ef42bf3314ecb3261c6133266a/v12-draft/specs/communication/http-post.md)）

所以：

- `--send never`：只有 NapCat quick-reply → 一条（群聊带引用）
- `--send auto/always`：bridge 的直接 + quick-reply 的引用 → **两条**

`[发送]` 日志只记录 bridge 的那一条，所以只看日志会以为“只发了一次”。

## 上一轮为什么误判“发不出去”

上一轮我们为了验证投递，**自己用 Python 直接 POST 到 8080** 构造假事件。
那条路径不经过 NapCat，所以 HTTP 响应里的 `reply` 没人消费——于是看到“QQ 里没有”，
误以为 `--send never` 导致静默，改成了 auto。真实用户消息是 NapCat 发来的，
它的 HTTP 客户端会处理响应里的 `reply`。

历史也印证了这点：

- 707 条群聊记录里，bot 的正常回复都是**引用回复**— 不是 agent 自己调的 API；
  群会话的 ACP 记录里**没有任何发送工具调用**，prompt 也不暴露 message_id）
- 少数直接发的 bot 消息来自**主动开口**（`[主动] 开口`，Ticker 用 `client.send` 直接发）

## 修复

- `start_bot.ps1`、`run_daemon.bot_command`：`--send` 改回 **`never`**
- 提示文字更新：`发送策略：never（桥不发；NapCat quick-reply 会发 HTTP 响应里的 reply）`
- 保留 `--send auto` 的实现（备查）但默认不用
- 新增 `tests/test_quick_reply.py`：`--send never` 时 `Bot.handle` 必须返回 `reply` 字段
  且**不能**自己调 `client.send`——这是 quick-reply 的契约

## 现在的行为

- 群聊：一条引用回复（NapCat quick-reply）
- 私聊：一条直接回复（NapCat quick-reply，私聊不带引用）
- 主动开口：bridge 直接发（Ticker 不经过 HTTP 事件，没有 quick-reply）
- bot 已重启：`send=never`，`/health ok`，哨兵 s1/s2/s3 在跑
- `1434 tests OK`
