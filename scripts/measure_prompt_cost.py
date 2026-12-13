"""量一下每轮 prompt 的固定开销：钱花在哪。"""

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.memory import MemoryStore, describe_for_agent  # noqa: E402
from eel.lorebook import Lorebook  # noqa: E402
from eel.persona import load as load_persona  # noqa: E402
from eel.qqtext import FRAME  # noqa: E402

persona = load_persona(ROOT / "specs" / "eel-persona.json")
store = MemoryStore(ROOT / "runs" / "qq-bot" / "memory")
lore = Lorebook(ROOT / "runs" / "qq-bot" / "lore" / "global.jsonl")

# 粗略换算：中文约 1 token ≈ 1.5 字，英文约 4 字符
def tokens(text: str) -> int:
    han = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - han
    return int(han / 1.5 + other / 4)


parts = {
    "桥接说明 FRAME": FRAME,
    "L0 人设 persona": persona.prompt_block(),
    "记忆层说明书": describe_for_agent(store, "private-2651208410"),
    "记忆注入 [已知]": store.render_block("private-2651208410", "夜航"),
    "设定注入 [设定]": lore.render_block("夜航"),
}

total = 0
print(f"{'组件':<22}{'字符':>8}{'≈tokens':>10}")
print("-" * 42)
for name, text in parts.items():
    count = tokens(text)
    total += count
    print(f"{name:<22}{len(text):>8}{count:>10}")

print("-" * 42)
print(f"{'固定开销合计':<22}{'':>8}{total:>10}")

# 记忆条数对注入的影响
for scope in ("private-2651208410", "group-263735866"):
    active = store.active(scope)
    print(f"\n{scope}: 活跃 {len(active)} 条")

print(f"\n设定条目: {len(lore.all())} 条")
