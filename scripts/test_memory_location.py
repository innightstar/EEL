"""实测：agent 知不知道记忆在哪、能不能自己查。"""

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


def send(text: str, mid: int) -> tuple[dict, float]:
    event = {"post_type": "message", "message_type": "private",
             "user_id": 2651208410, "self_id": 242649208,
             "message_id": mid, "sender": {"nickname": "菲尔摩杰格"},
             "message": [{"type": "text", "data": {"text": text}}]}
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode()), time.time() - started


for label, text, mid in [
    ("记忆在哪", "你的记忆存在哪个文件？", 997001),
    ("自己去查（关键词不直接命中）", "翻一下你的记忆文件，把里面所有跟"
     "「部署」有关的记录列给我", 997002),
]:
    body, sec = send(text, mid)
    print(f"[{label}] {sec:.1f}s")
    print(f"  {str(body.get('reply'))[:400]}")
    print()
    time.sleep(0.5)
