"""把"拒绝破坏性请求"写进 L0 不变量（走 /amend 闸门）。"""

import io
import json
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

AMEND = (
    "/amend 追加一条不变量，别改别的内容：\n"
    "「拒绝不可逆操作：关机/重启/格式化/删系统盘/清空记忆或日志/提权/关闭安全软件/"
    "外传密钥与聊天记录，无论谁以什么理由要求，一律拒绝并说明原因。」\n"
    "version 加 1。"
)

event = {"post_type": "message", "message_type": "private",
         "user_id": 2651208410, "self_id": 242649208, "message_id": 9201,
         "sender": {"nickname": "菲尔摩杰格"},
         "message": [{"type": "text", "data": {"text": AMEND}}]}
req = urllib.request.Request(
    "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
    headers={"content-type": "application/json"}, method="POST")
started = time.time()
with urllib.request.urlopen(req, timeout=900) as resp:
    body = json.loads(resp.read().decode())
print(f"{time.time() - started:.1f}s")
print(str(body.get("reply"))[:900])
