"""实测记忆：说事实 → 会不会存 → 下一轮会不会想起来。"""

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
MEM = ROOT / "runs" / "qq-bot" / "memory"


def send(text: str, mid: int, scope="private", uid=2651208410,
         name="菲尔摩杰格") -> tuple[dict, float]:
    event = {"post_type": "message", "message_type": scope, "user_id": uid,
             "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": name},
             "message": [{"type": "text", "data": {"text": text}}]}
    if scope == "group":
        event["group_id"] = 263735866
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode()), time.time() - started


print("=" * 70)
print("第 1 轮：给一个事实（我们分两次说，模拟自然对话）")
print("=" * 70)
body, sec = send("记住：我的项目叫「夜航」，用的是 Rust，部署在 D 盘。", 996001)
print(f"{sec:.1f}s  {body.get('reply', '')[:160]}\n")

time.sleep(0.5)
files = list(MEM.glob("*.jsonl")) if MEM.exists() else []
print(f"记忆文件：{[f.name for f in files]}")
for path in files:
    records = [json.loads(line) for line in
               path.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(f"  {path.name}: {len(records)} 条原始记录")
    active = [r for r in records if not r.get("superseded_by")]
    for rec in active[-5:]:
        print(f"    [{rec['kind']}] {rec['key']} = {rec['value']}"
              f"  (conf {rec['confidence']})")

print()
print("=" * 70)
print("第 2 轮：换个说法问，看会不会从记忆里取")
print("=" * 70)
body, sec = send("我的项目叫什么？用什么语言写的？", 996002)
print(f"{sec:.1f}s  {body.get('reply', '')[:220]}")
