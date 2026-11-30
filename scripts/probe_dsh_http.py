"""用 `x-dsh-auth-token` 探本地 DSH 的 HTTP 接口。

令牌从 `~/.dsh/.credentials.yaml` 的 browser-session secret 取。
**不打印令牌本身**，只打印状态码与响应片段。
"""

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:65114"
CREDS = Path.home() / ".dsh" / ".credentials.yaml"


def token() -> str:
    text = CREDS.read_text(encoding="utf-8", errors="replace")
    # browser-session 段里的 secret
    block = re.split(r"- client-connection/browser-session", text)
    if len(block) > 1:
        m = re.search(r"secret:\s*(\S+)", block[1])
        if m:
            return m.group(1).strip()
    m = re.search(r"secret:\s*(\S+)", text)
    return m.group(1).strip() if m else ""


def call(path: str, method: str = "GET", body: dict | None = None,
         tok: str = "") -> tuple[int, str]:
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("x-dsh-auth-token", tok)
    if data:
        req.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, resp.read()[:400].decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:200].decode("utf-8", "replace")
    except Exception as exc:                      # 连接层失败
        return 0, f"{type(exc).__name__}: {exc}"


def main() -> None:
    tok = token()
    print(f"令牌：{'已取到' if tok else '没找到'}（长度 {len(tok)}）")
    if not tok:
        return

    probes = [
        ("/api/ping", "GET", None),
        ("/api/v1/tools", "GET", None),
        ("/api/session.export", "GET", None),
    ]
    for path, method, body in probes:
        status, text = call(path, method, body, tok)
        print(f"\n{method} {path} -> {status}")
        print("  " + text.replace("\n", " ")[:300])


if __name__ == "__main__":
    main()
