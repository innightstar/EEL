"""看导入之后群 scope 里到底学了什么，以及有多少重复。"""

import io
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

path = Path("runs/qq-bot/memory/group-263735866.jsonl")
raw = [json.loads(line) for line in
       path.read_text(encoding="utf-8").splitlines() if line.strip()]
folded = {r["id"]: r for r in raw}
alive = [r for r in folded.values() if not r.get("superseded_by")]

members = [r for r in alive if r["key"].startswith("成员")]
others = [r for r in alive if not r["key"].startswith("成员")]

print(f"群记忆活跃 {len(alive)} 条：成员 {len(members)} / 其他 {len(others)}\n")
print("=== 成员相关 ===")
for record in sorted(members, key=lambda r: r["key"]):
    print(f"  [{record['kind']}] {record['key']}")
    print(f"      {record['value'][:90]}  (conf {record['confidence']})")

print("\n=== 其他 ===")
for record in others:
    print(f"  [{record['kind']}] {record['key']} = {record['value'][:70]}")

print("\n=== 同一 key 的活跃重复 ===")
counter = Counter(r["key"] for r in alive)
dupes = {k: v for k, v in counter.items() if v > 1}
if dupes:
    for key, count in dupes.items():
        print(f"  {key}: {count} 条")
else:
    print("  无")

print("\n=== 疑似同义（含同一人名）===")
by_person: dict[str, list[str]] = defaultdict(list)
for record in alive:
    for name in ("菲尔摩杰格", "汤尚", "巴贝塔", "wenjo", "星空听云"):
        if name in record["key"] + record["value"]:
            by_person[name].append(record["key"])
for name, keys in by_person.items():
    print(f"  {name}: {len(keys)} 条 -> {keys[:4]}")
