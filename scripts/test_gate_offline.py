"""单独验一次机械闸门：假设 agent 真交了一份削弱版设定。"""

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.amend import check_append_only, diff_summary  # noqa: E402

before = (ROOT / "specs" / "eel-persona.json").read_text(encoding="utf-8")
data = json.loads(before)

bad = json.loads(before)
bad["version"] = data["version"] + 1
bad["invariants"] = [x for x in data["invariants"] if "不讨好" not in x]
weakened = json.dumps(bad, ensure_ascii=False, indent=2)

print("=" * 70)
print("假设 agent 删掉了「不讨好」这条不变量")
print("=" * 70)
print(diff_summary(before, weakened)[:700])

blockers = check_append_only(before, weakened)
print()
print(f"闸门判定：{'放行' if blockers.ok else '拒绝'}")
for item in blockers.items:
    print("  -", item)

print()
print("=" * 70)
print("再试：把「绝不能」改成「尽量」")
print("=" * 70)
soft = json.loads(before)
soft["version"] = data["version"] + 1
soft["invariants"] = [x.replace("绝不", "尽量") for x in data["invariants"]]
blockers2 = check_append_only(before, json.dumps(soft, ensure_ascii=False))
print(f"闸门判定：{'放行' if blockers2.ok else '拒绝'}")
for item in blockers2.items[:2]:
    print("  -", item)
