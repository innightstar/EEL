# DSH（DeepSeek Harness）接口调查

> 目的：给 `eel/feedback.py` 接真模型，先确认**平台怎么拉起 Agent**。
> 全部结论来自本机实测与 asar 内代码字符串，未使用推测。

## 一、这台机器上的 DSH 长什么样

| 项 | 值 |
|---|---|
| 应用本体 | `D:\DeepseekHarness\DeepSeek Harness.exe`（Electron） |
| 代码 | `D:\DeepseekHarness\resources\app.asar`（单文件，182 MB，内含 `dsh/`） |
| 原生模块 | `app.asar.unpacked\dsh\node_modules\…`（node-pty / koffi / @img 等） |
| 运行期根 | `C:\Users\26512\.dsh`（`profiles` / `sessions` / `storages` / `.credentials.yaml`） |
| 当前 profile | `desktop`（bundles：`@deepseek-ai/dsh-base` + `@deepseek-ai/dsh-web-app`） |
| 本地服务 | `127.0.0.1:65114`（宿主进程 `dsh-desktop-host\lib\index.js`） |
| 会话存储 | `~/.dsh/storages/session_projcache/sessions/<session-id>.json` |

## 二、本地 HTTP 接口（实测）

端口 `65114`，**需要鉴权**。未带鉴权时返回 `401 unauthorized`。

| 路由 | 方法 | 实测 | 说明 |
|---|---|---|---|
| `/api/ping` | GET | 401 | 存活探测 |
| `/api/session.export` | GET/POST | 401 | 导出会话 |
| `/api/file` | GET/POST | 401 | 文件读写 |
| `/api/session/uploadFileBinary` | POST | 401 | 二进制上传 |
| `/api/remote.mux` | GET | 401 | **主通道**：会话事件流 |
| `/api/remote.mux` | POST | **连接被中止** | 需要它自己的握手，不是普通 REST |
| `/api/changes.{summary,diff,open}` | — | — | 变更视图 |
| `/api/present.{open,host}` | — | — | 展示 |
| `/api/experimental-inspector/bootstrap` | GET | — | 调试引导 |
| `/api/v1/tools` | — | 401 | 工具清单 |
| `/api/v1/graphql` | POST | — | GraphQL |
| `/acp` | POST | **405** | 只接 WebSocket 升级 |
| `/acp` | GET+Upgrade | **静默关闭** | 本机未启用 ACP |

鉴权：服务端代码里是 `isAuthorized(req.headers.authorization)`。
`x-dsh-auth-token` **不是**本地服务的令牌——它是发给 `api.deepseek.com` 的
账号令牌（见 `~/.dsh/.credentials.yaml` 的 `DEEPSEEK_API_KEY`）。

## 三、ACP：真正的"拉起 Agent"接口

代码里有一套完整的 **ACP（Agent Client Protocol）** 实现：

- `class AcpServer`：注释写明"Handles one Streamable HTTP ACP request"；
- 传输两种：**Streamable HTTP** 与 **WebSocket**（`ws://127.0.0.1:<port>/acp`）；
- 升级响应带 `Acp-Connection-Id` 头；
- JSON-RPC 方法：`initialize` → `session/new`（参数 `{cwd, mcpServers}`）→
  会话内请求，服务端推送 `session/update` 通知；
- **首帧必须是 `initialize`**：代码明确"closes pre-created WebSocket connections
  when the first frame is not initialize"。

本机实测：`POST /acp` 返回 405；用裸 WS 握手（带/不带 Origin、子协议、
`Bearer example-token`）**全部被静默关闭**。
结论：**这套 ACP 服务在这个 profile 上没有启用**。它是能力，不是当前状态的接口。

## 四、模型侧可用的三个接缝（按可用性排序）

| # | 接缝 | 现在能用吗 | 适合什么 |
|---|---|---|---|
| A | **DeepSeek API** + `~/.dsh/.credentials.yaml` 里的 key | ✅ 立刻 | `feedback.py` 只需一次"文本进 / 文本出" |
| B | **ACP** `session/prompt` | ❌ 未启用 | 需要真 Agent（带工具、文件系统）做提案 |
| C | 平台内 `subagent` / `workflow` 工具 | ⚠️ 仅限 agent 回合内 | 本会话里的委派，脚本无法直接调 |

## 五、EEL 这边怎么接（已实现）

`eel/feedback.py` 只规定**契约**，不规定**传输**：

```python
class ModelFeedback:
    def __init__(self, call):        # call: (prompt) -> text
        self._call = call
    def propose(self, brief) -> Feedback:
        return parse_feedback(self._call(PROMPT_HEAD + brief.to_text()), brief)
```

`call` 由外部注入，可以是上面 A / B / C 任意一种。配套的 `parse_feedback`
是**防御性**的：

| 模型输出 | 处理 |
|---|---|
| 选了不存在的选项 | 拒绝，`escalate=true` |
| 重提被拒过的选项 | 拒绝，`escalate=true` |
| 没有给理由 | 拒绝，`escalate=true` |
| 非 JSON / 空 / 数组 | 拒绝，`escalate=true` |

理由：我们实测过模型会把"质量为 0 时面积下降"当成进步。
**解析层的怀疑，比调用本身更重要。**

## 六、接 ACP 还需要什么

1. 让 profile 启用 ACP 服务（当前没有监听）；
2. 拿到本地 `authorization` 令牌（`~/.dsh` 里未找到；可能在宿主进程环境或
   renderer 的启动载荷 `window.__DSH_BOOT__` 里）；
3. 按第三节的 JSON-RPC 形态实现 `initialize` / `session/new` / `session/prompt`。

这三件都不需要改 EEL——`ModelFeedback.call` 换实现即可。
