"""向量索引命令行：建索引 / 试检索。

```bash
python -m eel.embed_cli --build
python -m eel.embed_cli --query "他希望你回话有多长" --scope private-2651208410
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from . import db
from .embed import OnnxEmbedder, build_index, search


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.embed_cli")
    parser.add_argument("--db", default="runs/qq-bot/memory.db")
    parser.add_argument("--model", default="models/bge-small-zh-v1.5")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--query", default="")
    parser.add_argument("--scope", default="")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args(argv)

    embedder = OnnxEmbedder(args.model)
    conn = db.connect(Path(args.db))

    if args.build:
        count = build_index(conn, embedder)
        print(f"向量索引已建：{count} 条（dim {embedder.dim}）")
        return 0

    if args.query:
        rows = search(conn, embedder, args.query, scope=args.scope,
                      limit=args.limit)
        print(f"向量检索：{len(rows)} 条")
        for row in rows:
            print(f"  {row['score']:.3f}  [{row['kind']}] {row['key']}："
                  f"{str(row['value'])[:80]}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
