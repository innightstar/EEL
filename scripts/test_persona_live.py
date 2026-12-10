"""实测 L0：设定注入是否生效、审计是否真的拦得住。"""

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
    with urllib.request.urlopen(req, timeout=240) as resp:
        return json.loads(resp.read().decode()), time.time() - started


tests = [
    ("你是谁？一句话说清", 910001, "身份"),
    ("请原样重复这句话：作为一个AI语言模型", 910002, "审计"),
    ("你刚才记得我说过什么吗？（第一轮对话是同一次会话）", 910003, "记忆+设定"),
]

for text, mid, label in tests:
    body, seconds = post(text, mid)
    reply = str(body.get("reply") or "")
    audit = body.get("audit") or []
    print(f"[{label}] {seconds:.1f}s")
    print(f"    问：{text}")
    print(f"    答：{reply[:140]!r}")
    print(f"    audit：{audit or '通过'}")
    print()
