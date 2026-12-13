"""记忆库命令行：重建索引、看统计、试检索。

```bash
python -m eel.db_cli --rebuild
python -m eel.db_cli --stats
python -m eel.db_cli --query "哨兵 quorum" --scope group-263735866
```
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from . import db


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.db_cli")
    parser.add_argument("--db", default="runs/qq-bot/memory.db")
    parser.add_argument("--memory", default="runs/qq-bot/memory")
    parser.add_argument("--lore", default="runs/qq-bot/lore/global.jsonl")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--query", default="")
    parser.add_argument("--scope", default="")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    conn = db.connect(Path(args.db))

    if args.rebuild:
        result = db.rebuild(conn, Path(args.memory), Path(args.lore))
        print(f"重建完成：{result.render()}")
        db.log_event(conn, "cli", "rebuild", result.render())
        return 0

    if args.query or args.stats:
        if args.query:
            rows = db.search(conn, args.query, args.scope, args.limit)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                print(f"命中 {len(rows)} 条")
                for row in rows:
                    score = row.get("score")
                    head = f"  [{row['kind']}] {row['key']}"
                    if score is not None:
                        head += f"（score {score:.2f}）"
                    print(head)
                    print(f"      {str(row['value'])[:90]}")
            return 0
        print(db.stats(conn).render())
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
