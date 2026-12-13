"""记忆整理命令行。

```bash
python -m eel.memory_consolidate            # 只看计划（默认）
python -m eel.memory_consolidate --apply    # 真合并
python -m eel.memory_consolidate --apply --scope group-263735866
```
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from .memory import MemoryStore
from .memory_consolidate import apply_plan, build_plan, scopes


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.memory_consolidate")
    parser.add_argument("--root", default="runs/qq-bot/memory")
    parser.add_argument("--scope", default="", help="只整理某个 scope")
    parser.add_argument("--apply", action="store_true", help="真的写入")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root)
    targets = [args.scope] if args.scope else scopes(root)
    store = MemoryStore(root)

    total = {"merged": 0, "rewritten": 0, "kept": 0, "errors": 0}
    for scope in targets:
        plan = build_plan(store, scope)
        before = len(store.active(scope))
        if args.json:
            print(json.dumps({
                "scope": scope, "before": before,
                "groups": len(plan.groups), "to_merge": len(plan.merges),
                "fuzzy": len(plan.fuzzy)}, ensure_ascii=False))
        else:
            print(f"\n=== {scope}（活跃 {before} 条）===")
            print(plan.render())

        if args.apply and plan.groups:
            stats = apply_plan(store, scope, plan)
            for key, value in stats.items():
                total[key] += value
            after = len(store.active(scope))
            print(f"  → 执行：{stats}；活跃 {before} → {after}")

    if args.apply:
        print(f"\n合计：{total}")
    else:
        print("\n（只看了计划。确认后加 --apply）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
