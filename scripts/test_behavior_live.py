"""实测：把精力调低，看回复是不是变短、变敷衍。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def send(text, mid, uid=2651208410, scope="private"):
    event = {"post_type": "message", "message_type": scope,
             "user_id": uid, "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": "菲尔摩杰格"},
             "message": [{"type": "text", "data": {"text": text}}]}
    if scope == "group":
        event["group_id"] = 263735866
    req = urllib.request.Request(
        "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode()), time.time() - started


QUESTION = "帮我解释一下 Redis 的哨兵机制是怎么做故障转移的，越详细越好"

print("=" * 60)
print("低精力（energy=0.15, mood=-0.4）")
print("=" * 60)
body, sec = send(QUESTION, 8001)
low = str(body.get("reply") or "")
print(f"{sec:.1f}s · {len(low)} 字")
print(low[:400])
