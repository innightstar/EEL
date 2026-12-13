import io
import sys
from pathlib import Path

sys.path.insert(0, ".")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.memory import MemoryStore, _bigrams
from eel.memory_consolidate import build_plan

store = MemoryStore(Path("runs/qq-bot/memory"))
active = store.active("private-2651208410")


def jaccard(a: str, b: str) -> float:
    left, right = _bigrams(a), _bigrams(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


light = [m for m in active if "夜航" in m.value and m.kind == "fact"]
print("夜航 fact 记录:", len(light))
for i in range(len(light)):
    for j in range(i + 1, len(light)):
        print(f"  {jaccard(light[i].value, light[j].value):.2f}  "
              f"{light[i].value[:22]} || {light[j].value[:22]}")

plan = build_plan(store, "private-2651208410")
print("\nplan groups:", len(plan.groups), "merges:", len(plan.merges))
for group in plan.merges:
    print(f"  {group.key}: {len(group.records)} 条")
