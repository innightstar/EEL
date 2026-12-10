# 接入 QQ（OneBot）

## 结论先说

**本机现在接不了真 QQ**：QQ 客户端在跑（`D:\QQ\QQ.exe`，8 个进程），但没有任何
OneBot 桥，也没有标准端口在听。要做到"QQ 里跟 EEL 聊"，必须先装一个桥。

同时确认：**DSH 没有现成的 DeepSeek 聊天接入插件**（205 个插件 / 24 个 bundle
里都没有；只有 `deepseek-chat-import`，那是导入导出）。

## 探测结果（实测）

| 检查 | 结果 |
|---|---|
| QQ 客户端 | ✅ 在跑 |
| NapCat / LLOneBot / go-cqhttp / Lagrange 目录 | ❌ 都没有 |
| 端口 3000 / 3001 / 5700 / 6700 / 8080 / 8081 | ❌ 没有监听 |
| DSH 插件里的 QQ 渠道 | ❌ 无 |

## 已实现：OneBot 适配器（不依赖 QQ 就能测）

`eel/onebot.py` + `scripts/run_qq_bot.py`，用假桥跑通了端到端：

```
→ 回复：收到：帮我看看分级记忆现在什么情况
→ 发往桥：/send_private_msg  {'user_id': 42, 'message': '...'}
→ 重复消息：duplicate
→ 统计：{'handled': 1, 'skipped': 1, 'errors': 0}
→ 会话数：1，该会话轮次：2
→ L3 落盘：cold/artifacts/turns/turn-001.json, turn-002.json
```

### 三条它已经做对的事

1. **去重**：同一个 `message_id` 不会回复两次（群里重发很难看）。
2. **不理自己**：`self_id` 的消息跳过，否则会自问自答。
3. **会话隔离**：每个 (私聊/群, peer) 一个 `ChatSession`——
   **同一人上下文连续，不同人互不污染**，各自一套 L1/L2/L3。

## 要接真 QQ，三步

1. 装 **NapCat**（<https://github.com/NapNeko/NapCatQQ>，接管已登录的 QQNT）；
2. 在它的 WebUI 里开 **HTTP 服务端**（默认 3000）和 **HTTP 上报**，
   上报地址填 `http://127.0.0.1:8080/`；记下 token；
3. 跑：

```bash
python eel-replica/scripts/run_qq_bot.py \
  --base-url http://127.0.0.1:3000 --token <token>
```

先不接模型、只验接线：

```bash
python eel-replica/scripts/run_qq_bot.py --offline
```

（`--offline` 用回声回复，验证"QQ 发消息 → 收到回复"这条路通不通。）

## 换成别的桥

只要它说 OneBot v11，就不用改代码：`--base-url` 指过去即可。
LLOneBot / go-cqhttp / Lagrange 都是同一协议。

## 一个不用 QQ 的替代

DSH 自带 Web GUI——你现在就在里面。如果只是要"一个能长期聊的界面"，
直接用 DSH 会话比接 QQ 省事：它已经有会话持久化、上下文压缩、工具调用。
接 QQ 的唯一额外价值是**手机可用**和**群里多人用**。

## 边界

- **`--offline` 模式不接模型**：只验证接线，回复是回声。
- **同步处理**：一次一条事件，群里刷屏会排队。量大要改异步或投队列。
- **没有权限控制**：谁私聊都会得到回复、都消耗 token。上线前要加白名单。
