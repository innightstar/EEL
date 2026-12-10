import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.onebot import Bot, OneBotClient, serve_http  # noqa: E402


class _Collector:
    def __init__(self):
        self.seen = []

    def say(self, text):
        self.seen.append(text)
        return {"reply": "ok"}


class TestChunkedBody(unittest.TestCase):
    """NapCat 用 chunked 上报；不支持就会把每条消息读成空 body。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.chat = _Collector()
        client = OneBotClient("http://127.0.0.1:1")
        client.send = lambda inc, text: {"status": "ok"}   # 这个测试只关心收
        self.bot = Bot(client, lambda inc: self.chat, allowlist=_allow_all())
        self.port = _free_port()
        self.thread = threading.Thread(
            target=serve_http,
            args=(self.bot, "127.0.0.1", self.port),
            daemon=True)
        self.thread.start()
        import time
        time.sleep(0.6)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _post_chunked(self, payload: dict) -> int:
        body = json.dumps(payload).encode()
        # 手工构造 chunked 请求
        import socket
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        head = (f"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                f"Content-Type: application/json\r\n"
                f"Transfer-Encoding: chunked\r\n\r\n").encode()
        sock.sendall(head)
        for i in range(0, len(body), 16):
            part = body[i:i + 16]
            sock.sendall(f"{len(part):x}\r\n".encode() + part + b"\r\n")
        sock.sendall(b"0\r\n\r\n")
        response = sock.recv(4096)
        sock.close()
        return int(response.split(b" ")[1].decode())

    def test_chunked_message_is_parsed(self):
        code = self._post_chunked({
            "post_type": "message", "message_type": "private",
            "user_id": 42, "self_id": 1, "message_id": 1,
            "raw_message": "你好"})
        self.assertEqual(code, 200)
        self.assertEqual(len(self.chat.seen), 1,
                         "chunked body 必须被读出来，否则消息全丢")
        payload = self.chat.seen[0]
        # Bot 现在传的是 Incoming（带发送者与消息段），正文在 .text 里
        text = payload.text if hasattr(payload, "text") else str(payload)
        self.assertEqual(text, "你好")


def _allow_all():
    from eel.allowlist import AllowList
    return AllowList.from_config({"users": ["*"]})


def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


if __name__ == "__main__":
    unittest.main()
