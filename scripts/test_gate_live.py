"""实测群聊门控：闲聊不回、提问回、@ 必回，并记录耗时差。"""

import io
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BOT = "http://127.0.0.1:8080/"
SELF = 242649208


def group(text, segments=None, uid=2651208410, name="菲尔摩杰格", mid=0):
    event = {"post_type": "message", "message_type": "group",
             "group_id": 263735866, "user_id": uid, "self_id": SELF,
             "message_id": mid, "sender": {"nickname": name},
             "message": segments or [{"type": "text", "data": {"text": text}}]}
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        body = json.loads(resp.read().decode())
    return body, time.time() - started


cases = [
    ("闲聊（应不回）", group("今天好热啊，空调都坏了", mid=1001)),
    ("附和（应不回）", group("确实，热死了", mid=1002)),
    ("提问（应回）", group("Redis 的 TTL 到期后 key 会立刻消失吗？", mid=1003)),
    ("@点名（应回）", group("在吗", segments=[
        {"type": "at", "data": {"qq": str(SELF)}},
        {"type": "text", "data": {"text": " 在吗"}}], mid=1004)),
]

print("=" * 72)
for label, (body, seconds) in cases:
    gate = body.get("gate") or {}
    state = "不回" if body.get("skipped") == "no-reply" else "回"
    print(f"[{label}] {seconds:.1f}s → {state}")
    if gate:
        print(f"   trigger={gate.get('trigger')} reason={gate.get('reason')}")
    reply = str(body.get("reply") or "")[:150]
    if reply:
        print(f"   reply: {reply}")
    print()
print("=" * 72)
