"""探一下 NapCat 能给多少群历史消息。"""

import io
import json
import sys
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

TOKEN = "2qYwFR-4aSrL9ZcGhDdsnX5u"
BASE = "http://127.0.0.1:3000"


def call(action: str, payload: dict) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{BASE}/{action}", data=data, method="POST",
        headers={"content-type": "application/json",
                 "authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


body = call("get_group_msg_history", {"group_id": 263735866, "count": 20})
print("status:", body.get("status"), "retcode:", body.get("retcode"))
messages = (body.get("data") or {}).get("messages") or []
print("拿到条数:", len(messages))
for msg in messages[-5:]:
    sender = (msg.get("sender") or {})
    raw = str(msg.get("raw_message") or "")[:80]
    print(f"  [{msg.get('message_id')}] {sender.get('nickname')}"
          f"({msg.get('user_id')}): {raw}")
