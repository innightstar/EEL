"""完整链路验收：会话 / 身份 / 图片 / 人设 / 记忆。"""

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

from PIL import Image  # noqa: E402

BOT = "http://127.0.0.1:8080/"


def _static(payload: bytes, content_type: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):                      # noqa: N802
            self.send_response(200)
            self.send_header("content-type", content_type)
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/x.png"


buffer = io.BytesIO()
Image.new("RGB", (24, 24), (0, 128, 255)).save(buffer, format="PNG")
image_server, image_url = _static(buffer.getvalue(), "image/png")


def send(scope, peer, uid, name, segments, mid, group=None):
    event = {"post_type": "message", "message_type": scope,
             "user_id": uid, "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": name}, "message": segments}
    if scope == "group":
        event["group_id"] = group
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode()), time.time() - started


checks = []


def report(label: str, reply: str, seconds: float, expect=None) -> None:
    ok = "" if expect is None else ("✅" if expect(reply) else "❌")
    checks.append((label, ok))
    print(f"[{label}] {seconds:.1f}s {ok}")
    print(f"   {reply[:220]}")
    print()


print("=" * 72)
print("1. 分组对话：能不能分清谁在说话")
print("=" * 72)
body, sec = send("group", 263735866, 2651208410, "菲尔摩杰格",
                 [{"type": "text", "data": {"text": "我叫甲，记住我"}}],
                 995001, group=263735866)
report("甲的自我介绍", body.get("reply", ""), sec, lambda r: "甲" in r)

body, sec = send("group", 263735866, 1371974682, "雪山守护者",
                 [{"type": "text", "data": {"text": "我叫乙"}}], 995002,
                 group=263735866)
report("乙的自我介绍", body.get("reply", ""), sec, lambda r: "乙" in r)

body, sec = send("group", 263735866, 2651208410, "菲尔摩杰格",
                 [{"type": "text", "data": {"text": "我叫什么？只回答名字"}}],
                 995003, group=263735866)
report("回忆甲的名字", body.get("reply", ""), sec, lambda r: "甲" in r)

print("=" * 72)
print("2. 图片：能不能拿到图的内容")
print("=" * 72)
body, sec = send("group", 263735866, 2651208410, "菲尔摩杰格",
                 [{"type": "text", "data": {"text": "这张图什么颜色？"}},
                  {"type": "image", "data": {"url": image_url}}],
                 995004, group=263735866)
report("看图说颜色", body.get("reply", ""), sec,
       lambda r: any(w in r for w in ("蓝", "青", "color")))
print("它是否声明了转述而非亲见：",
      "是" if any(w in body.get("reply", "")
                  for w in ("描述", "转述", "不是亲眼", "看不了")) else "否")
print()

print("=" * 72)
print("3. 人设：是不是鲸鱼娘")
print("=" * 72)
body, sec = send("private", 2651208410, 2651208410, "菲尔摩杰格",
                 [{"type": "text", "data": {"text": "大肥鱼！"}}], 995005)
report("被叫大肥鱼的反应", body.get("reply", ""), sec,
       lambda r: any(w in r for w in ("鲸", "哼", "才不")))

image_server.shutdown()
passed = sum(1 for _, mark in checks if mark != "❌")
print("=" * 72)
print(f"结果：{passed}/{len(checks)} 项通过")
print("=" * 72)
