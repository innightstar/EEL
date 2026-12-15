import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

MESSAGE = "我之前说过希望你回话多长？"
event = {"post_type": "message", "message_type": "private",
         "user_id": 2651208410, "self_id": 242649208,
         "message_id": 9501, "sender": {"nickname": "菲尔摩杰格"},
         "message": [{"type": "text", "data": {"text": MESSAGE}}]}
request = urllib.request.Request(
    "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
    headers={"content-type": "application/json"}, method="POST")
started = time.time()
with urllib.request.urlopen(request, timeout=600) as response:
    body = json.loads(response.read().decode())
print(f"耗时 {time.time() - started:.1f}s")
print("回复：")
print(str(body.get("reply") or "")[:600])
