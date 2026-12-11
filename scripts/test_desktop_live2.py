"""实测：agent 用固定入口截图（不依赖它自己找 python）。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def send(text, mid):
    event = {"post_type": "message", "message_type": "private",
             "user_id": 2651208410, "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": "菲尔摩杰格"},
             "message": [{"type": "text", "data": {"text": text}}]}
    req = urllib.request.Request(
        "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=900) as resp:
        return json.loads(resp.read().decode()), time.time() - started


body, seconds = send(
    "用 eel-desktop 技能：scripts\\desktop.cmd 截图，然后用 read_image 看图，"
    "告诉我屏幕最前面是什么、分辨率多少。", 3002)
print(f"{seconds:.1f}s")
print(str(body.get("reply"))[:600])
