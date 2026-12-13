import io
import json
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

memory = Path("runs/qq-bot/memory/self.jsonl")
if memory.exists():
    rows = [json.loads(line) for line in
            memory.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(f"self scope: {len(rows)} 条")
    for record in rows[-6:]:
        print(f"  [{record['kind']}] {record['key']} = {record['value'][:90]}")
        aliases = record.get("aliases") or []
        if aliases:
            print(f"      来源: {str(aliases[0])[:70]}")
else:
    print("没有 self.jsonl")

lore = Path("runs/qq-bot/lore/global.jsonl")
if lore.exists():
    entries = [json.loads(line) for line in
               lore.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(f"\nlorebook: {len(entries)} 条")
    for entry in entries[-5:]:
        print(f"  {entry.get('name')}: {str(entry.get('cognition'))[:80]}")
