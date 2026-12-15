"""海马体工具入口：会话 Agent 通过它回忆/记住。

```bash
python -m eel.hippocampus_cli recall --scope private-2651208410 \
       --need "用户的项目名称" --need "他讨厌的称呼"
python -m eel.hippocampus_cli remember --scope ... --kind fact \
       --key "fact/x" --value "…"
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from .hippocampus import Hippocampus, Recall


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.hippocampus_cli",
                                     description="海马体：回忆与记住")
    parser.add_argument("action", choices=("recall", "remember"))
    parser.add_argument("--scope", required=True)
    parser.add_argument("--need", action="append", default=[],
                        help="想回忆什么（可重复）")
    parser.add_argument("--kinds", default="",
                        help="逗号分隔的 kind 过滤")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--vector", action="store_true",
                        help="本地向量检索（bge-small-zh ONNX）")
    parser.add_argument("--semantic", action="store_true",
                        help="用 LLM 改写需求，多路检索后合并（慢一点，准一点）")
    parser.add_argument("--kind", default="fact")
    parser.add_argument("--key", default="")
    parser.add_argument("--value", default="")
    parser.add_argument("--confidence", type=float, default=0.6)
    parser.add_argument("--name", default="")
    parser.add_argument("--memory", default="runs/qq-bot/memory")
    parser.add_argument("--db", default="runs/qq-bot/memory.db")

    args = parser.parse_args(argv)
    embedder = None
    if args.vector:
        try:
            from .embed import OnnxEmbedder

            embedder = OnnxEmbedder()
        except Exception as exc:
            print(f"向量模型不可用（退回关键词）：{exc}", file=sys.stderr)
    hc = Hippocampus(db_path=Path(args.db), memory_root=args.memory,
                     embedder=embedder)

    if args.action == "recall":
        needs = args.need or [args.key]
        if not needs or not any(n.strip() for n in needs):
            print("至少给一个 --need", file=sys.stderr)
            return 2
        kinds = [k for k in args.kinds.split(",") if k] or None
        if args.semantic:
            from .semantic import make_expander, semantic_recall

            expand = make_expander()
            merged = Recall()
            for need in needs:
                one = semantic_recall(hc, args.scope, need, expand,
                                      limit=args.limit)
                merged.hits.extend(one.hits)
                if one.unmet:
                    merged.unmet.extend(one.unmet)
            result = merged
        else:
            result = hc.recall(args.scope, needs, kinds=kinds,
                               limit=args.limit,
                               min_confidence=args.min_confidence)
        print(result.render())
        return 0

    if not (args.key and args.value):
        print("remember 需要 --key 和 --value", file=sys.stderr)
        return 2
    memory, errors = hc.remember(args.scope, args.kind, args.key, args.value,
                                 confidence=args.confidence, name=args.name)
    if errors:
        print("写入被拒：" + "；".join(errors), file=sys.stderr)
        return 3
    print(f"已记住 {args.key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
