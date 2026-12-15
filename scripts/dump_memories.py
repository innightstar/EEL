import io
import json
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

root = Path("runs/qq-bot/memory")
for path in sorted(root.glob("*.jsonl")):
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]
    active = [r for r in rows if not r.get("superseded_by")]
    print(f"\n=== {path.name}: {len(active)} 条活跃 ===")
    for record in active[-14:]:
        print(f"  [{record.get('kind')}] {record.get('key')}"
              f" | {str(record.get('value'))[:60]}")
