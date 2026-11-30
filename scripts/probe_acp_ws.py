"""手写最小 WebSocket 客户端，确认 DSH 的 ACP 接口。

`/acp` 只接 WS 升级（POST 返回 405），所以必须走 ws://。
这里不引第三方库：握手 + 帧编解码各几十行，够验证接口形态。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import sys

HOST, PORT, PATH = "127.0.0.1", 65114, "/acp"


class WS:
    def __init__(self, host: str = HOST, port: int = PORT, path: str = PATH) -> None:
        self.sock = socket.create_connection((host, port), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise RuntimeError("握手期间连接被关闭")
            head += chunk
        self.handshake = head.decode("latin-1").splitlines()[0]
        self.buf = b""

    # ---- 帧 ----
    def send_text(self, text: str) -> None:
        payload = text.encode()
        header = bytearray([0x81])                     # FIN + text
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_text(self) -> str | None:
        b0, b1 = self._read(2)
        opcode = b0 & 0x0F
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._read(8))[0]
        payload = self._read(n)
        if opcode == 0x8:
            return None                                # close
        if opcode == 0x9:                              # ping → pong
            return self.recv_text()
        return payload.decode("utf-8", "replace")


def rpc(ws: WS, method: str, params: dict, req_id: int, wait: int = 6) -> dict | None:
    ws.send_text(json.dumps({"jsonrpc": "2.0", "id": req_id,
                             "method": method, "params": params}))
    for _ in range(wait):
        text = ws.recv_text()
        if text is None:
            return None
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            print(f"    (非 JSON 帧) {text[:120]}")
            continue
        if msg.get("id") == req_id:
            return msg
        # 通知类消息（session/update 等）先打出来
        print(f"    [通知] {str(msg)[:160]}")
    return None


def main() -> None:
    try:
        ws = WS()
    except Exception as exc:
        print(f"连接失败：{type(exc).__name__}: {exc}")
        return
    print("握手：" + ws.handshake)

    print("\n--- initialize ---")
    res = rpc(ws, "initialize", {"protocolVersion": 1, "clientCapabilities": {}}, 1)
    print(json.dumps(res, ensure_ascii=False)[:900] if res else "（无响应）")

    print("\n--- session/new ---")
    res2 = rpc(ws, "session/new", {"cwd": os.getcwd(), "mcpServers": []}, 2)
    print(json.dumps(res2, ensure_ascii=False)[:600] if res2 else "（无响应）")

    ws.sock.close()


if __name__ == "__main__":
    main()
