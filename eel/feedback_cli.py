"""隐式反馈命令行：看累计信号、清理。

```bash
python -m eel.feedback_cli stats
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from .implicit_feedback import load, stats


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.feedback_cli")
    parser.add_argument("action", choices=("stats", "tail"))
    parser.add_argument("--path", default="runs/qq-bot/feedback.jsonl")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)

    rows = load(Path(args.path))
    if args.action == "tail":
        for row in rows[-args.limit:]:
            print(f"{row.get('at')} {row.get('kind')}/{row.get('target')} "
                  f"val={row.get('valence')} conf={row.get('confidence')} "
                  f"「{str(row.get('evidence'))[:40]}」")
        return 0

    print(stats(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
