"""对比 v1 与 v2 草案的 prompt 块，看注入后会变成什么样。"""

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.persona import load  # noqa: E402

v1 = load(ROOT / "specs" / "eel-persona.json")
v2 = load(ROOT / "specs" / "eel-persona.v2-draft.json")

print("=" * 72)
print(f"当前 v{v1.version}  digest={v1.digest}")
print("=" * 72)
print(v1.prompt_block())

print()
print("=" * 72)
print(f"草案 v{v2.version}  digest={v2.digest}")
print("=" * 72)
print(v2.prompt_block())

print()
print("=" * 72)
print(f"token 估算：v1 ≈ {len(v1.prompt_block())} 字，"
      f"v2 ≈ {len(v2.prompt_block())} 字 "
      f"（+{len(v2.prompt_block()) - len(v1.prompt_block())} 字/轮）")
print(f"审计差异：v1 禁用词 {len(v1.banned)} 条，v2 禁用词 {len(v2.banned)} 条")
print("=" * 72)
