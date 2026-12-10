"""实测对抗校验：浅问题 vs 深问题，看裁判是否区分、重写是否发生。"""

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
    ("EEL 的 L0 设定为什么不能折叠？", 930001),
    ("帮我评价一下 EEL 这个项目好不好", 930002),
]

for text, mid in CASES:
    body, seconds = post(text, mid)
    reply = str(body.get("reply") or "")
    print("=" * 70)
    print(f"问：{text}")
    print(f"耗时：{seconds:.1f}s")
    print(f"答：{reply[:400]}")
    print(f"audit：{body.get('audit')}")
    print()
