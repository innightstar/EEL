"""对抗校验前后对比：从 L3 记录里取 first_reply 与最终 reply。"""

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
EX_DIR = (ROOT / "runs" / "qq-bot" / "cold" / "private-2651208410"
          / "artifacts" / "exchange")


def post(text: str, mid: int) -> dict:
    event = {"post_type": "message", "message_type": "private",
             "user_id": 2651208410, "self_id": 242649208,
             "message_id": mid, "raw_message": text}
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode())


before = {p.name for p in EX_DIR.glob("*.json")}
question = "为什么 L0 设定要放在监管层，而不是让执行层自己管？两句话说清"
body = post(question, 950001)
print(f"问：{question}")
print(f"答：{str(body.get('reply'))[:300]}")
print()

time.sleep(0.5)
new_files = sorted({p.name for p in EX_DIR.glob("*.json")} - before)
if not new_files:
    print("（没找到新记录）")
    raise SystemExit(0)

path = EX_DIR / new_files[-1]
payload = json.loads(path.read_text(encoding="utf-8"))
data = payload.get("payload") or payload
adv = data.get("adversary") or {}
print("=" * 70)
print(f"对抗判定：{adv.get('verdict')} / severity={adv.get('severity')}")
for issue in (adv.get("issues") or [])[:3]:
    print(f"  - [{issue.get('type')}] sev={issue.get('severity')} "
          f"{str(issue.get('detail'))[:100]}")
print(f"是否重写：{data.get('revised')}")
if data.get("first_reply"):
    print()
    print("--- 重写前 ---")
    print(str(data["first_reply"])[:400])
