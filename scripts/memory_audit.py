"""记忆落盘体检：每个 scope 一个文件、活跃记录数、是否有跨 scope 混用。"""

import io
import json
import sys
from collections import Counter
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = Path("runs/qq-bot/memory")
for path in sorted(ROOT.glob("*.jsonl")):
    raw = [json.loads(line) for line in
           path.read_text(encoding="utf-8").splitlines() if line.strip()]
    folded: dict[str, dict] = {}
    for record in raw:
        folded[record["id"]] = record
    alive = [r for r in folded.values() if not r.get("superseded_by")]
    kinds = Counter(r["kind"] for r in alive)
    print(f"{path.name}: 原始 {len(raw)} 行 / 去重 {len(folded)} / "
          f"活跃 {len(alive)}   {dict(kinds)}")
    for record in alive[:6]:
        value = record["value"][:60]
        print(f"    [{record['kind']}] {record['key']} = {value}")
    print()

# 跨 scope 检查：同一个 key 是否出现在多个 scope
by_scope: dict[str, set[str]] = {}
for path in ROOT.glob("*.jsonl"):
    scope = path.stem
    raw = [json.loads(line) for line in
           path.read_text(encoding="utf-8").splitlines() if line.strip()]
    folded = {r["id"]: r for r in raw}
    by_scope[scope] = {r["key"] for r in folded.values()
                       if not r.get("superseded_by")}

if len(by_scope) > 1:
    names = list(by_scope)
    print("=== 跨 scope 同 key 检查 ===")
    shared = False
    for i, left in enumerate(names):
        for right in names[i + 1:]:
            overlap = by_scope[left] & by_scope[right]
            if overlap:
                shared = True
                print(f"  {left} ∩ {right}: {sorted(overlap)[:5]}")
    if not shared:
        print("  没有同 key 跨 scope（隔离正常）")
