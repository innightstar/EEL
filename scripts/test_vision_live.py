"""端到端：起一个假视觉端点，验证图片描述真的进了 agent 的输入。"""

import io
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from PIL import Image  # noqa: E402


class VisionStub(BaseHTTPRequestHandler):
    def do_POST(self):                          # noqa: N802
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        payload = json.dumps({"choices": [{"message": {
            "content": "一张纯红色的方形图片，没有文字。"}}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):
        return


vlm = HTTPServer(("127.0.0.1", 8131), VisionStub)
threading.Thread(target=vlm.serve_forever, daemon=True).start()

# 图床：提供一张红图
buffer = io.BytesIO()
Image.new("RGB", (16, 16), (255, 0, 0)).save(buffer, format="PNG")
PNG = buffer.getvalue()


class ImageStub(BaseHTTPRequestHandler):
    def do_GET(self):                           # noqa: N802
        self.send_response(200)
        self.send_header("content-type", "image/png")
        self.send_header("content-length", str(len(PNG)))
        self.end_headers()
        self.wfile.write(PNG)

    def log_message(self, *a):
        return


images = HTTPServer(("127.0.0.1", 8132), ImageStub)
threading.Thread(target=images.serve_forever, daemon=True).start()

event = {"post_type": "message", "message_type": "group",
         "group_id": 263735866, "user_id": 2651208410, "self_id": 242649208,
         "message_id": 992001, "sender": {"nickname": "菲尔摩杰格"},
         "message": [{"type": "text", "data": {"text": "这张图什么颜色？"}},
                     {"type": "image",
                      "data": {"url": "http://127.0.0.1:8132/r.png"}}]}

req = urllib.request.Request(
    "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
    headers={"content-type": "application/json"}, method="POST")
started = time.time()
with urllib.request.urlopen(req, timeout=300) as resp:
    body = json.loads(resp.read().decode())
print(f"{time.time() - started:.1f}s")
print("reply:", str(body.get("reply"))[:300])

vlm.shutdown()
images.shutdown()
