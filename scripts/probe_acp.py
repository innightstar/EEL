"""确认 ACP 接口：POST /acp 发 JSON-RPC `initialize`，看它回什么。"""

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:65114"


def rpc(method: str, params: dict, req_id: int = 1, path: str = "/acp") -> tuple[int, str]:
    body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method,
                       "params": params}).encode()
    req = urllib.request.Request(BASE + path, data=body, method="POST")
    req.add_header("content-type", "application/json")
    req.add_header("accept", "application/json, text/event-stream")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read()[:800].decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:400].decode("utf-8", "replace")
    except Exception as exc:
        return 0, f"{type(exc).__name__}: {exc}"


def main() -> None:
    attempts = [
        ("/acp", "initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
        ("/acp", "initialize", {"protocolVersion": "1", "clientCapabilities": {}}),
        ("/api/acp", "initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
    ]
    for path, method, params in attempts:
        status, text = rpc(method, params, path=path)
        print(f"POST {path} {method} -> {status}")
        print("  " + text.replace("\n", " ")[:500])
        print()


if __name__ == "__main__":
    main()
