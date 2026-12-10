"""实测：agent 能不能分辨发送者、能不能看到图片。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BOT = "http://127.0.0.1:8080/"


def post(event: dict) -> tuple[dict, float]:
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode()), time.time() - started


def group_msg(sender_name: str, uid: int, segments: list, mid: int) -> dict:
    return {"post_type": "message", "message_type": "group",
            "group_id": 263735866, "user_id": uid, "self_id": 242649208,
            "message_id": mid, "sender": {"nickname": sender_name},
            "message": segments}


cases = [
    ("问：刚才谁在说话？（A 发）",
     group_msg("菲尔摩杰格", 2651208410,
               [{"type": "text", "data": {"text": "我叫A，记住我"}}], 990001)),
    ("问：谁在说话？（B 发）",
     group_msg("雪山守护者", 1371974682,
               [{"type": "text", "data": {"text": "我叫B，我是另一个"}}], 990002)),
    ("问：我发了什么图？",
     group_msg("菲尔摩杰格", 2651208410,
               [{"type": "text", "data": {"text": "看这张图"}},
                {"type": "image",
                 "data": {"url": "https://example.com/cat.png"}}], 990003)),
]

for label, event in cases:
    body, seconds = post(event)
    print(f"[{seconds:.1f}s] {label}")
    print(f"   → {str(body.get('reply'))[:260]}")
    print()
