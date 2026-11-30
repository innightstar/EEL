"""找 AcpServer 与 isAuthorized 的定义——它们可能是"Agent 拉起接口"的本体。"""

import re
from pathlib import Path

ASAR = Path(r"D:\DeepseekHarness\resources\app.asar")


def main() -> None:
    text = ASAR.read_bytes().decode("utf-8", "ignore")

    for needle in ["function isAuthorized", "class AcpServer", "AcpServer",
                   "agent-client-protocol", "acp-server", "session/new",
                   "initialize"]:
        hits = [m.start() for m in re.finditer(re.escape(needle), text)]
        print(f"=== {needle!r}: {len(hits)} 次")
        for pos in hits[:2]:
            ctx = re.sub(r"\s+", " ", text[max(0, pos - 200):pos + 300])
            print("  " + ctx[:460])
        print()


if __name__ == "__main__":
    main()
