"""抓住 WS 握手的原始响应，看服务端为什么拒。

变体：不带 Origin / 带 Origin / 带子协议 / 带 authorization。
"""

import base64
import os
import socket

HOST, PORT, PATH = "127.0.0.1", 65114, "/acp"


def attempt(label: str, extra: list[str]) -> None:
    sock = socket.create_connection((HOST, PORT), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    lines = [
        f"GET {PATH} HTTP/1.1",
        f"Host: {HOST}:{PORT}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
        *extra,
        "",
        "",
    ]
    sock.sendall("\r\n".join(lines).encode())
    sock.settimeout(5)
    data = b""
    try:
        while len(data) < 2000:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
            if b"\r\n\r\n" in data:
                break
    except socket.timeout:
        pass
    finally:
        sock.close()
    text = data.decode("latin-1", "replace")
    first = text.splitlines()[0] if text else "(无响应，直接关闭)"
    print(f"{label:28s} -> {first}")
    body = text.split("\r\n\r\n", 1)[-1].strip()
    if body:
        print("     body:", body[:160].replace("\n", " "))


def main() -> None:
    attempt("裸握手", [])
    attempt("带 Origin", [f"Origin: http://{HOST}:{PORT}"])
    attempt("带子协议 acp", ["Sec-WebSocket-Protocol: acp"])
    attempt("带子协议 jsonrpc", ["Sec-WebSocket-Protocol: jsonrpc"])
    attempt("带 Bearer example-token", ["Authorization: Bearer example-token"])


if __name__ == "__main__":
    main()
