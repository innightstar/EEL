"""找本地 65114 服务的鉴权逻辑：它凭什么判 401。"""

import re
from pathlib import Path

ASAR = Path(r"D:\DeepseekHarness\resources\app.asar")


def main() -> None:
    text = ASAR.read_bytes().decode("utf-8", "ignore")

    for needle in ["unauthorized", "experimental-inspector/bootstrap", "x-dsh-session",
                   "dsh-web", "webToken", "authToken"]:
        hits = [m.start() for m in re.finditer(re.escape(needle), text)]
        print(f"=== {needle!r}: {len(hits)} 次")
        seen: set[str] = set()
        for pos in hits[:3]:
            ctx = re.sub(r"\s+", " ", text[max(0, pos - 220):pos + 220])
            key = ctx[:70]
            if key in seen:
                continue
            seen.add(key)
            print("  " + ctx[:340])
        print()


if __name__ == "__main__":
    main()
