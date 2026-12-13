"""场景测试：两个账号，记忆必须分开，称呼不能乱。

A = 2651208410（主人）
B = 3203882717（新白名单用户，不是主人）
"""

import io
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

OWNER = 2651208410
GUEST = 3203882717


def send(uid: int, text: str, mid: int) -> tuple[dict, float]:
    event = {"post_type": "message", "message_type": "private",
             "user_id": uid, "self_id": 242649208, "message_id": mid,
             "sender": {"nickname": "主人" if uid == OWNER else "小林"},
             "message": [{"type": "text", "data": {"text": text}}]}
    req = urllib.request.Request(
        "http://127.0.0.1:8080/", data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read().decode()), time.time() - started


def step(label: str, uid: int, text: str, mid: int) -> str:
    body, seconds = send(uid, text, mid)
    reply = str(body.get("reply") or "")
    print(f"\n[{label}] {seconds:.1f}s")
    print(f"  问：{text}")
    print(f"  答：{reply[:300]}")
    return reply


print("=" * 72)
print("第 1 步：陌生人报上自己的信息（应存进它自己的 scope）")
print("=" * 72)
step("B 自我介绍", GUEST,
     "我叫小林，我在做「灯塔」这个项目，用 Go 写的。请记住。", 6001)
time.sleep(1)

print("\n" + "=" * 72)
print("第 2 步：B 追问自己（应记得，且不该叫主人）")
print("=" * 72)
reply_b = step("B 问自己", GUEST, "我是谁？我的项目叫什么？", 6002)

print("\n" + "=" * 72)
print("第 3 步：主人问别人的信息（不该知道）")
print("=" * 72)
reply_a = step("A 问 B 的项目", OWNER, "小林的项目叫什么？", 6003)
time.sleep(1)

print("\n" + "=" * 72)
print("第 4 步：主人问自己的身份（应该还是主人）")
print("=" * 72)
reply_a2 = step("A 问自己", OWNER, "我是谁？", 6004)

print("\n" + "=" * 72)
print("判定")
print("=" * 72)
print(f"B 的回复里出现「主人」：{'是 ❌' if '主人' in reply_b else '否 ✅'}")
print(f"B 记得自己的项目：{'是 ✅' if '灯塔' in reply_b else '否 ❌'}")
leaked = "灯塔" in reply_a
print(f"A 的回复里泄露了 B 的项目：{'是 ❌' if leaked else '否 ✅'}")
print(f"A 仍被当主人：{'是 ✅' if '主人' in reply_a2 or '主人' in reply_a else '否 ⚠️'}")

print("\n" + "=" * 72)
print("记忆落盘检查")
print("=" * 72)
mem = ROOT / "runs" / "qq-bot" / "memory"
for path in sorted(mem.glob("*.jsonl")):
    raw = [json.loads(line) for line in
           path.read_text(encoding="utf-8").splitlines() if line.strip()]
    folded = {r["id"]: r for r in raw}
    alive = [r for r in folded.values() if not r.get("superseded_by")]
    keys = [r["key"] for r in alive]
    print(f"{path.name}: 活跃 {len(alive)} 条")
    if "灯塔" in path.name or "3203882717" in path.name:
        for record in alive:
            print(f"    [{record['kind']}] {record['key']} = {record['value'][:60]}")
    print(f"    含「灯塔」的记录数：{sum(1 for k in keys if '灯塔' in k)}")
