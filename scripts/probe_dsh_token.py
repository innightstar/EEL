"""看 `x-dsh-auth-token` 在代码里是怎么被赋值的——找到令牌来源。"""

import re
import sys
from pathlib import Path

ASAR = Path(r"D:\DeepseekHarness\resources\app.asar")


def main() -> None:
    text = ASAR.read_bytes().decode("utf-8", "ignore")
    needle = "x-dsh-auth-token"
    hits = [m.start() for m in re.finditer(needle, text)]
    print(f"出现 {len(hits)} 次\n")
    seen: set[str] = set()
    for pos in hits[:12]:
        ctx = text[max(0, pos - 260):pos + 160]
        ctx = re.sub(r"\s+", " ", ctx)
        if ctx[:80] in seen:
            continue
        seen.add(ctx[:80])
        print(f"--- @{pos} ---")
        print(ctx[:400])
        print()


if __name__ == "__main__":
    main()
