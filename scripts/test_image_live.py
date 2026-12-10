"""实测：图片能不能被下载并被 agent 看到（用真实生成的小 PNG）。"""

import io
import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

# 用 PIL 生成一张纯红 8x8 图，避免手写 hex 出错
from PIL import Image  # noqa: E402

buffer = io.BytesIO()
Image.new("RGB", (8, 8), (255, 0, 0)).save(buffer, format="PNG")
PNG = buffer.getvalue()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):                          # noqa: N802
        self.send_response(200)
        self.send_header("content-type", "image/png")
        self.send_header("content-length", str(len(PNG)))
        self.end_headers()
        self.wfile.write(PNG)

    def log_message(self, *a):
        return


server = HTTPServer(("127.0.0.1", 8123), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(f"本地图床：http://127.0.0.1:8123/x.png （{len(PNG)} 字节纯红图）")

event = {"post_type": "message", "message_type": "group",
         "group_id": 263735866, "user_id": 2651208410, "self_id": 242649208,
         "message_id": 991001, "sender": {"nickname": "菲尔摩杰格"},
         "message": [{"type": "text", "data": {"text": "这张图是什么颜色的？"}},
                     {"type": "image",
                      "data": {"url": "http://127.0.0.1:8123/x.png"}}]}

req = urllib.request.Request(
    "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
    headers={"content-type": "application/json"}, method="POST")
started = time.time()
with urllib.request.urlopen(req, timeout=300) as resp:
    body = json.loads(resp.read().decode())
print(f"{time.time() - started:.1f}s")
print("reply:", str(body.get("reply"))[:300])

media = ROOT / "runs" / "qq-bot" / "media"
files = list(media.glob("*")) if media.exists() else []
print(f"\n本地媒体：{len(files)} 个文件")
for f in files[:3]:
    print("  ", f.name, f.stat().st_size, "字节")

server.shutdown()
