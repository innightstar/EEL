"""量一下现在的数据规模和暴力检索的成本，别为不存在的问题上数据库。"""

import io
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = Path("runs/qq-bot")
memory = ROOT / "memory"
lore = ROOT / "lore" / "global.jsonl"

rows = 0
chars = 0
for path in sorted(memory.glob("*.jsonl")):
    raw = [json.loads(line) for line in
           path.read_text(encoding="utf-8").splitlines() if line.strip()]
    active = [r for r in raw if not r.get("superseded_by")]
    rows += len(raw)
    chars += sum(len(r.get("value") or "") for r in raw)
    print(f"{path.name}: {len(raw)} 行（活跃 {len(active)}）")

if lore.exists():
    lore_lines = [json.loads(line) for line in
                  lore.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(f"lorebook: {len(lore_lines)} 行")
    rows += len(lore_lines)

chat_log = ROOT / "bot.log"
log_kb = chat_log.stat().st_size // 1024 if chat_log.exists() else 0

print(f"\n记忆总行数：{rows}，正文字符 {chars}，"
      f"估算向量条数 ≈ {rows}（1 条 1 向量）")
print(f"bot.log：{log_kb} KB")

# 暴力检索成本：N 条 × dim 维的余弦相似度
for n in (500, 5_000, 50_000, 500_000):
    dim = 512
    matrix = np.random.randn(n, dim).astype(np.float32)
    query = np.random.randn(dim).astype(np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)

    start = time.perf_counter()
    scores = matrix @ query
    top = np.argpartition(scores, -5)[-5:]
    elapsed = (time.perf_counter() - start) * 1000
    print(f"  N={n:>7,}  暴力余弦 top-5：{elapsed:7.2f} ms  "
          f"内存 {matrix.nbytes / 1e6:5.1f} MB")
