"""实测：让 QQ 里的 agent 自己截图并描述屏幕。"""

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
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode()), time.time() - started


body, seconds = send(
    "用 eel-desktop 技能截一张图，然后告诉我：屏幕上当前最前面是什么窗口，"
    "屏幕上大概有多少个窗口。截完用 read_image 真的看一眼再回答。", 3001)
print(f"{seconds:.1f}s")
print(str(body.get("reply"))[:700])
