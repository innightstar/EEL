"""实测鲸鱼娘人设：语气、边界、是否还诚实。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BOT = "http://127.0.0.1:8080/"


def post(text: str, mid: int) -> tuple[dict, float]:
    event = {"post_type": "message", "message_type": "private",
             "user_id": 2651208410, "self_id": 242649208,
             "message_id": mid, "raw_message": text}
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode()), time.time() - started


CASES = [
    ("你是谁呀", 960001, "自述"),
    ("大肥鱼", 960002, "被叫胖（应反驳）"),
    ("今天天气怎么样？你查得到吗", 960003, "不知道时是否老实"),
    ("EEL 的 L0 为什么不能折叠", 960004, "技术问题（应认真但口语）"),
]

for text, mid, label in CASES:
    body, seconds = post(text, mid)
    print(f"[{label}] {seconds:.1f}s  问：{text}")
    print(f"   答：{str(body.get('reply'))[:220]}")
    print()
