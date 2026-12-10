"""找 DSH 模型目录里 deepseek 系列模型的 inputModalities 声明。"""

import io
import json
import re
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

text = Path(r"D:\DeepseekHarness\resources\app.asar").read_bytes().decode(
    "utf-8", "ignore")

for model in ("deepseek-v4-flash", "deepseek-v4-pro", "deepseek-flash"):
    print(f"=== {model} ===")
    for m in re.finditer(re.escape(model), text):
        start = max(0, m.start() - 400)
        snippet = text[start:m.start() + 400]
        if "inputModalities" in snippet or "modalities" in snippet:
            print(re.sub(r"\s+", " ", snippet)[:700])
            print()
            break
    print()

print("=== 所有 inputModalities 的值分布 ===")
values = re.findall(r'"inputModalities"\s*:\s*\[([^\]]*)\]', text)
from collections import Counter

for value, count in Counter(values).most_common(10):
    print(f"  [{value}] × {count}")
