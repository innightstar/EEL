"""实测：设定集是否被注入并影响回答。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def send(text, mid, uid=2651208410):
    event = {"post_type": "message", "message_type": "private",
             "user_id": uid, "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": "菲尔摩杰格"},
             "message": [{"type": "text", "data": {"text": text}}]}
    req = urllib.request.Request(
        "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode()), time.time() - started


for label, text, mid in [
    ("提到夜航", "夜航现在什么情况？你知道多少？", 7001),
    ("提到无关物", "一箱奶怎么保存？", 7002),
]:
    body, seconds = send(text, mid)
    print(f"\n[{label}] {seconds:.1f}s")
    print(f"  问：{text}")
    print(f"  答：{str(body.get('reply'))[:350]}")
    time.sleep(0.5)
