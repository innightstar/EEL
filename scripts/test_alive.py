import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def send(text, mid, scope="private"):
    event = {"post_type": "message", "message_type": scope,
             "user_id": 2651208410, "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": "菲尔摩杰格"},
             "message": [{"type": "text", "data": {"text": text}}]}
    if scope == "group":
        event["group_id"] = 263735866
    req = urllib.request.Request(
        "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode()), time.time() - started


for label, text, mid, scope in [
    ("私聊", "醒醒，你在吗", 2001, "private"),
    ("群聊", "在吗", 2002, "group"),
]:
    body, seconds = send(text, mid, scope)
    print(f"[{label}] {seconds:.1f}s ok={body.get('ok')} "
          f"skipped={body.get('skipped')}")
    print("   ", str(body.get("reply"))[:200])
