"""看 Web 客户端怎么建立 WS 连接：路径、查询参数、鉴权头。"""

import re
from pathlib import Path

ASAR = Path(r"D:\DeepseekHarness\resources\app.asar")


def show(text: str, needle: str, before: int, after: int, limit: int = 3) -> None:
    hits = [m.start() for m in re.finditer(re.escape(needle), text)]
    print(f"=== {needle!r}: {len(hits)} 次")
    seen: set[str] = set()
    shown = 0
    for pos in hits:
        ctx = re.sub(r"\s+", " ", text[max(0, pos - before):pos + after])
        if ctx[:60] in seen:
            continue
        seen.add(ctx[:60])
        print("  " + ctx[:520])
        shown += 1
        if shown >= limit:
            break
    print()


def main() -> None:
    text = ASAR.read_bytes().decode("utf-8", "ignore")
    show(text, "new WebSocket(", 260, 320)
    show(text, "WebSocket(", 200, 300, limit=2)
    show(text, "Acp-Connection-Id", 200, 260, limit=2)
    show(text, "prepareWebSocketUpgrade", 200, 400, limit=2)


if __name__ == "__main__":
    main()
