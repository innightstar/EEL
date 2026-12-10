"""假 ACP 服务端：用来测客户端逻辑，不依赖真 DSH。

它按探针实测到的真实帧格式说话，包括：
- initialize / session/new / session/prompt / session/cancel
- 流式 session/update（thought → message → usage）
- 一个 session/request_permission 请求，验证客户端会回答而不是卡死
"""

import json
import sys
import tempfile
import threading


def main() -> None:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    sessions: dict[str, list[str]] = {}
    counter = {"n": 0}

    def out(frame: dict) -> None:
        sys.stdout.write(json.dumps(frame, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = frame.get("method")
        rid = frame.get("id")
        params = frame.get("params") or {}

        if method == "initialize":
            out({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "fake-acp", "version": "0"},
                "agentCapabilities": {}, "authMethods": []}})

        elif method == "session/new":
            counter["n"] += 1
            sid = f"fake-session-{counter['n']}"
            sessions[sid] = []
            out({"jsonrpc": "2.0", "id": rid,
                 "result": {"sessionId": sid, "configOptions": []}})

        elif method == "session/resume":
            sid = str(params.get("sessionId"))
            if sid in sessions:
                out({"jsonrpc": "2.0", "id": rid, "result": {}})
            else:
                out({"jsonrpc": "2.0", "id": rid,
                     "error": {"code": -32602, "message": "unknown session"}})

        elif method == "session/prompt":
            sid = str(params.get("sessionId"))
            text = ""
            for block in params.get("prompt") or []:
                if block.get("type") == "text":
                    text += str(block.get("text") or "")
            sessions.setdefault(sid, []).append(text)

            def stream() -> None:
                # 先问一次权限：客户端不回就会被卡住，这正是要测的
                out({"jsonrpc": "2.0", "id": 9001,
                     "method": "session/request_permission",
                     "params": {"sessionId": sid,
                                "options": [{"optionId": "allow-once",
                                             "kind": "allow_once"}]}})
                out({"jsonrpc": "2.0", "method": "session/update",
                     "params": {"sessionId": sid, "update": {
                         "sessionUpdate": "agent_thought_chunk",
                         "content": {"type": "text", "text": "思考中"}}}})
                out({"jsonrpc": "2.0", "method": "session/update",
                     "params": {"sessionId": sid, "update": {
                         "sessionUpdate": "agent_message_chunk",
                         "content": {"type": "text", "text": "回答："}}}})
                out({"jsonrpc": "2.0", "method": "session/update",
                     "params": {"sessionId": sid, "update": {
                         "sessionUpdate": "agent_message_chunk",
                         "content": {"type": "text", "text": text}}}})
                out({"jsonrpc": "2.0", "method": "session/update",
                     "params": {"sessionId": sid, "update": {
                         "sessionUpdate": "usage_update", "used": 123,
                         "size": 1000}}})
                out({"jsonrpc": "2.0", "id": rid,
                     "result": {"stopReason": "end_turn"}})

            threading.Thread(target=stream, daemon=True).start()

        elif method == "session/cancel":
            pass

        elif rid is not None:
            out({"jsonrpc": "2.0", "id": rid, "result": {}})


if __name__ == "__main__":
    main()
