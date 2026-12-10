"""记忆的命令行工具：agent 通过 pwsh 调用，读写都过校验。

## 为什么是 CLI 而不是 MCP

先试了 MCP（`session/new` 的 `mcpServers`，stdio 都实现了），但 ACP 侧没有把
工具挂进会话——试了带/不带 `type: stdio` 都不行。与其继续猜协议细节，
不如给一个**现在就能用**的接口：命令行。

对 agent 来说两者等价（它本来就有 pwsh）；对我们来说 CLI 可测、可调试、
不依赖尚未验证的挂载行为。

## 用法

```bash
python -m eel.memory_cli search "夜航" --scope private-2651208410
python -m eel.memory_cli list   --scope private-2651208410 --kind fact
python -m eel.memory_cli add    --scope private-2651208410 \
       --kind fact --key "项目" --value "夜航，用 Rust 写的" --confidence 0.9
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from .memory import KINDS, MemoryStore, describe_for_agent
from .memory_request import Need, fulfil


def _open(args: argparse.Namespace) -> MemoryStore:
    root = Path(args.root) if args.root else Path("runs/qq-bot/memory")
    return MemoryStore(root)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

    parser = argparse.ArgumentParser(prog="eel.memory_cli",
                                     description="EEL 记忆工具")
    parser.add_argument("action",
                        choices=("need", "search", "list", "add", "where"))
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("--scope", required=True)
    parser.add_argument("--root", default="")
    parser.add_argument("--kind", default="", choices=("", *KINDS))
    parser.add_argument("--key", default="")
    parser.add_argument("--value", default="")
    parser.add_argument("--confidence", type=float, default=0.6)
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--need", action="append", default=[],
                        help="要查的需求（可重复）：--need \"用户的项目名\"")
    parser.add_argument("--kinds", default="",
                        help="逗号分隔的 kind 过滤，配 --need 用")
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    args = parser.parse_args(argv)

    store = _open(args)

    if args.action == "where":
        print(describe_for_agent(store, args.scope))
        return 0

    if args.action == "need":
        raw = [{"about": text,
                "kinds": [k for k in args.kinds.split(",") if k] or None,
                "min_confidence": args.min_confidence,
                "limit": args.limit} for text in args.need]
        if not raw:
            print("至少给一个 --need", file=sys.stderr)
            return 2
        bundle = fulfil({"needs": raw}, store, args.scope)
        if args.json:
            import json as _json

            print(_json.dumps(bundle.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(bundle.render())
        return 0

    if args.action == "search":
        items = store.search(args.scope, args.query, k=args.limit)
        if args.kind:
            items = [m for m in items if m.kind == args.kind]
        if not items:
            print(f"（scope={args.scope} 没有匹配的记忆）")
            return 0
        for memory in items:
            print(f"{memory.id}\t{memory.kind}\t{memory.key}\t"
                  f"{memory.value}\tconf={memory.confidence}")
        return 0

    if args.action == "list":
        items = [m for m in store.active(args.scope)
                 if not args.kind or m.kind == args.kind]
        if not items:
            print("（空）")
            return 0
        for memory in items:
            print(f"{memory.id}\t{memory.kind}\t{memory.key}\t{memory.value}")
        return 0

    # add
    if not (args.key and args.value):
        print("写记忆需要 --key 和 --value", file=sys.stderr)
        return 2
    memory, errors = store.add({"kind": args.kind or "fact",
                                "key": args.key, "value": args.value,
                                "confidence": args.confidence},
                               args.scope, source="cli")
    if errors:
        print("写入被拒：" + "；".join(errors), file=sys.stderr)
        return 3
    print(f"已记录 {memory.id}\t{memory.kind}\t{memory.key}={memory.value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
