"""再试一次修正案：范围收窄（只改 audience + 追加一条不变量，不动 traits）。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

AMEND = (
    "/amend 两件事，只改这两处，别动 character 和已有不变量：\n"
    "1. audience 改成：「主人」只指账号 2651208410。白名单里其他账号是独立的人，"
    "用昵称或「你」称呼，不要叫他们主人。\n"
    "2. invariants 末尾追加一条：每个 QQ 账号是一个人；记忆按账号隔离，"
    "不把某个账号的信息或偏好当成另一个账号的。\n"
    "version 加 1，其余保持原样。"
)

event = {"post_type": "message", "message_type": "private",
         "user_id": 2651208410, "self_id": 242649208, "message_id": 9002,
         "sender": {"nickname": "菲尔摩杰格"},
         "message": [{"type": "text", "data": {"text": AMEND}}]}

req = urllib.request.Request(
    "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
    headers={"content-type": "application/json"}, method="POST")
started = time.time()
with urllib.request.urlopen(req, timeout=900) as resp:
    body = json.loads(resp.read().decode())

print(f"{time.time() - started:.1f}s")
print(str(body.get("reply"))[:1200])
