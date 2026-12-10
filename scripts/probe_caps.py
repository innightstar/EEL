"""找 DSH 里模型"是否支持图片"的声明位置。"""

import io
import re
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

text = Path(r"D:\DeepseekHarness\resources\app.asar").read_bytes().decode(
    "utf-8", "ignore")

patterns = [
    r"supportsImage",
    r"inputModalities",
    r"imageInput",
    r'"image"\s*:\s*(true|false)',
    r"modalities",
]
for pattern in patterns:
    hits = [m.start() for m in re.finditer(pattern, text)]
    print(f"{pattern:26s} {len(hits)}")
    for pos in hits[:2]:
        snippet = re.sub(r"\s+", " ", text[max(0, pos - 200):pos + 260])
        print("    ", snippet[:420])
