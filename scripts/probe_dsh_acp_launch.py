"""找 ACP 服务的启动方式：CLI 子命令？独立进程？某个开关？"""

import re
from pathlib import Path

ASAR = Path(r"D:\DeepseekHarness\resources\app.asar")


def main() -> None:
    text = ASAR.read_bytes().decode("utf-8", "ignore")

    patterns = [
        r'.{160}"acp".{200}',
        r".{160}'acp'.{200}",
        r".{120}acp\s+serve.{160}",
        r".{120}--acp.{160}",
    ]
    seen: set[str] = set()
    for pat in patterns:
        for m in re.finditer(pat, text):
            ctx = re.sub(r"\s+", " ", m.group(0))
            key = ctx[:60]
            if key in seen:
                continue
            seen.add(key)
            if any(w in ctx for w in ("argv", "command", "subcommand", "bin", "PORT",
                                      "listen", "spawn", "server")):
                print(ctx[:420])
                print()


if __name__ == "__main__":
    main()
