"""让 agent 走 /amend 修正案，改"主人"的定义 + 账号隔离。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

AMEND = (
    "/amend 两件事：\n"
    "1. 「主人」只指账号 2651208410 这一个人。白名单里其他账号是独立的人，"
    "用他们的昵称或「你」称呼，绝对不要叫他们主人。\n"
    "2. 每个 QQ 账号是一个独立的人。记忆必须按账号区分：A 账号说的信息"
    "不能在 B 账号的对话里当成已知事实，也不能把两个人的偏好混为一谈。\n"
    "请在 audience 里写清这两点，并在 invariants 末尾追加一条关于账号隔离的约束。"
)

event = {"post_type": "message", "message_type": "private",
         "user_id": 2651208410, "self_id": 242649208, "message_id": 9001,
         "sender": {"nickname": "菲尔摩杰格"},
         "message": [{"type": "text", "data": {"text": AMEND}}]}

req = urllib.request.Request(
    "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
    headers={"content-type": "application/json"}, method="POST")
started = time.time()
with urllib.request.urlopen(req, timeout=900) as resp:
    body = json.loads(resp.read().decode())

print(f"{time.time() - started:.1f}s")
print(str(body.get("reply"))[:1500])
