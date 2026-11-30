"""本地 RPC：把"反馈 Agent"放到进程外，用 JSON-RPC 调用。

为什么现在做这个：`feedback.py` 已经规定好契约（简报进、选择出），但**传输**
一直悬着。做成 RPC 之后，"谁来当这个 Agent"彻底解耦：

| 谁 | 怎么接 |
|---|---|
| 确定性规则 | 进程内 `RuleFeedback`（已有） |
| 本地模型 / 脚本 | 本模块的 RPC 服务（`serve`） |
| 远程服务 | 同一套 JSON-RPC，换承载（HTTP/2 或 WS） |

**传输选型**：本地用「行分隔 JSON-RPC over TCP」。理由不是它优雅，而是它
- 不需要 HTTP 服务器和鉴权，
- 一次连接可以连续调用（循环里要做几十次），
- 语义与远程 RPC 完全一致——将来换成 HTTP 承载时，**只换运输层，协议不变**。

错误码沿用 JSON-RPC 2.0：
`-32700` 解析失败 / `-32600` 非法请求 / `-32601` 方法不存在 / `-32602` 参数错 /
`-32603` 内部错。
"""

from __future__ import annotations

import json
import socket
import threading
from typing import Any

from .brief import Brief
from .feedback import Feedback, FeedbackAgent

METHOD = "feedback.propose"
PING = "system.ping"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def _dispatch(agent: FeedbackAgent, request: dict[str, Any]) -> dict[str, Any]:
    """处理一条 JSON-RPC 请求，返回响应（或错误）。从不抛异常给调用方。"""
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if request.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": INVALID_REQUEST, "message": "非法请求"}}

    if method == PING:
        return {"jsonrpc": "2.0", "id": req_id,
                "result": {"agent": getattr(agent, "name", "unknown")}}

    if method != METHOD:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": METHOD_NOT_FOUND, "message": f"没有方法 {method!r}"}}

    raw_brief = params.get("brief")
    if not isinstance(raw_brief, dict):
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": INVALID_PARAMS,
                          "message": "brief 必须是对象"}}
    try:
        brief = Brief.from_dict(raw_brief)
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": INVALID_PARAMS, "message": f"brief 不合法：{exc}"}}

    try:
        decision = agent.propose(brief)
    except Exception as exc:                      # 半个 agent 崩了也不该带走服务
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": INTERNAL_ERROR,
                          "message": f"{type(exc).__name__}: {exc}"}}

    if not isinstance(decision, Feedback):
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": INTERNAL_ERROR, "message": "agent 返回了非 Feedback"}}
    return {"jsonrpc": "2.0", "id": req_id, "result": decision.to_dict()}


class Server:
    """行分隔 JSON-RPC 服务。一个连接内可连续请求。"""

    def __init__(self, agent: FeedbackAgent, host: str = "127.0.0.1",
                 port: int = 0) -> None:
        self.agent = agent
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.listen(8)
        self.host, self.port = self.sock.getsockname()[:2]
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- 生命周期 ----
    def start(self) -> "Server":
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self) -> "Server":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # ---- 主循环 ----
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                self._serve_conn(conn)

    def _serve_conn(self, conn: socket.socket) -> None:
        with conn.makefile("rwb") as fh:
            while not self._stop.is_set():
                line = fh.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").strip()
                if not text:
                    continue
                try:
                    request = json.loads(text)
                except json.JSONDecodeError:
                    response = {"jsonrpc": "2.0", "id": None,
                                "error": {"code": PARSE_ERROR,
                                          "message": "不是合法 JSON"}}
                else:
                    response = _dispatch(self.agent, request)
                fh.write((json.dumps(response, ensure_ascii=False) + "\n").encode())
                fh.flush()


class RpcFeedback:
    """作为代理的 FeedbackAgent：把 propose 转成一次 RPC 调用。

    它和 `RuleFeedback` 满足同一个协议，所以循环代码一行都不用改。
    """

    name = "rpc-feedback"

    def __init__(self, host: str = "127.0.0.1", port: int = 0,
                 timeout: float = 30.0) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self._sock: socket.socket | None = None
        self._fh = None
        self._next_id = 0

    # ---- 连接 ----
    def _ensure(self):
        if self._fh is not None:
            return self._fh
        self._sock = socket.create_connection((self.host, self.port),
                                              timeout=self.timeout)
        self._fh = self._sock.makefile("rwb")
        return self._fh

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    # ---- 调用 ----
    def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        fh = self._ensure()
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": self._next_id,
                   "method": method, "params": params}
        fh.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
        fh.flush()
        line = fh.readline()
        if not line:
            raise ConnectionError("RPC 服务端关闭了连接")
        response = json.loads(line.decode("utf-8", "replace"))
        if "error" in response:
            err = response["error"]
            raise RuntimeError(f"RPC {err.get('code')}: {err.get('message')}")
        return response.get("result") or {}

    def ping(self) -> dict[str, Any]:
        return self._call(PING, {})

    def propose(self, brief: Brief) -> Feedback:
        return Feedback.from_dict(self._call(METHOD, {"brief": brief.to_dict()}))
