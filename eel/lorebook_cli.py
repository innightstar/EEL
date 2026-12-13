"""设定集命令行。

```bash
python -m eel.lorebook list
python -m eel.lorebook get --name 菲尔摩杰格
python -m eel.lorebook set --kind person --key 2651208410 --name 菲尔摩杰格 \
       --alias 天火魔龙 --attr 角色=群主 --cognition "做 EEL 项目，爱刨根问底"
python -m eel.lorebook show --text "菲尔摩杰格问夜航"   # 看会注入什么
```
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from .lorebook import KINDS, Lorebook


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.lorebook")
    parser.add_argument("action", choices=("list", "get", "set", "show"))
    parser.add_argument("--path", default="runs/qq-bot/lore/global.jsonl")
    parser.add_argument("--kind", default="thing", choices=KINDS)
    parser.add_argument("--key", default="")
    parser.add_argument("--name", default="")
    parser.add_argument("--alias", action="append", default=[])
    parser.add_argument("--attr", action="append", default=[],
                        help="属性，形式 k=v，可重复")
    parser.add_argument("--cognition", default="")
    parser.add_argument("--confidence", type=float, default=0.7)
    parser.add_argument("--source", default="cli")
    parser.add_argument("--text", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    book = Lorebook(Path(args.path))

    if args.action == "list":
        entries = book.all()
        if args.json:
            print(json.dumps([e.to_dict() for e in entries],
                             ensure_ascii=False, indent=2))
        else:
            print(f"{len(entries)} 条设定")
            for entry in entries:
                print(entry.render())
        return 0

    if args.action == "get":
        name = args.name or args.key
        entry = book.get(name)
        if entry is None:
            print(f"没有 {name!r} 的设定")
            return 1
        print(json.dumps(entry.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.action == "show":
        block = book.render_block(args.text)
        print(block or "（这段文本不会触发任何设定）")
        return 0

    attributes = {}
    for item in args.attr:
        key, _, value = item.partition("=")
        if key.strip():
            attributes[key.strip()] = value.strip()
    if not args.key and not args.name:
        print("set 需要 --key 或 --name", file=sys.stderr)
        return 2
    entry = book.upsert(kind=args.kind, key=args.key or args.name,
                        name=args.name, aliases=args.alias,
                        attributes=attributes, cognition=args.cognition,
                        confidence=args.confidence, source=args.source)
    print(json.dumps(entry.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
