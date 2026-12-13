"""实测：群里不 @ 它，看它会不会参与、以什么身份参与。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def group(text, mid, uid=1243651253, name="汤尚"):
    event = {"post_type": "message", "message_type": "group",
             "group_id": 263735866, "user_id": uid, "self_id": 242649208,
             "message_id": mid, "sender": {"nickname": name},
             "message": [{"type": "text", "data": {"text": text}}]}
    req = urllib.request.Request(
        "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode()), time.time() - started


cases = [
    ("纯闲聊（应旁观或不接）", "今天好热啊，空调都坏了", 9001),
    ("技术讨论（应参与）", "哨兵的 quorum 是 2 的话，两个哨兵挂一个还能切换吗", 9002),
    ("有人互相接话（应旁观）", "你这个配置写错了", 9003),
]

for label, text, mid in cases:
    body, seconds = group(text, mid)
    gate = body.get("gate") or {}
    role = gate.get("role") or "-"
    print(f"\n[{label}] {seconds:.1f}s")
    print(f"  问：{text}")
    print(f"  判定：{'参与' if gate.get('respond') else '不回'}"
          f" role={role} conf={gate.get('confidence')}")
    if gate.get("angle"):
        print(f"  角度：{gate.get('angle')}")
    reply = str(body.get("reply") or "")
    if reply:
        print(f"  回复：{reply[:200]}")
    time.sleep(1)
