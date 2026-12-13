import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.behavior import Behaviour  # noqa: E402
from eel.decay import DecayConfig, classify, strength  # noqa: E402


def stamp(days: float) -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%S",
                         time.localtime(time.time() - days * 86400))


print("=== 衰减下限 ===")
config = DecayConfig()
for days in (0, 30, 90, 365, 3650):
    record = {"kind": "fact", "confidence": 0.9,
              "created_at": stamp(days), "last_access_at": stamp(days),
              "hits": 0}
    print(f"  闲置 {days:>4} 天：分数 {strength(record, config):.3f}"
          f"  层级 {classify(record, config)}")

print("\n=== 学习精力 ===")
behaviour = Behaviour()
print(f"  初始：study={behaviour.state.study:.2f} "
      f"energy={behaviour.state.energy:.2f}")
for i in range(4):
    print(f"  第 {i + 1} 次学习前 can_study="
          f"{behaviour.can_study()}", end="")
    if behaviour.can_study():
        behaviour.on_study()
        print(f" → 学完 study={behaviour.state.study:.2f} "
              f"energy={behaviour.state.energy:.2f}")
    else:
        print(" → 学不动了")
