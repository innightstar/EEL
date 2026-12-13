import io
import json
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

path = Path("runs/amend-ledger.jsonl")
entries = [json.loads(line) for line in
           path.read_text(encoding="utf-8").splitlines() if line.strip()]
last = entries[-1]
print("applied:", last["applied"])
print("blockers:", last["blockers"])
print("from → to:", last["from"], "→", last["to"])
for review in last.get("reviews") or []:
    print(f"裁判{review['n']}: approve={review['approve']}")
    print(f"   理由：{review['reason'][:300]}")
