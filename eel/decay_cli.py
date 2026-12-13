"""衰减/淘汰命令行：看谁该降级，然后执行。

```bash
python -m eel.decay_cli --report
python -m eel.decay_cli --apply
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from . import db
from .decay import DecayConfig, apply_plan, log_plan, make_plan


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.decay_cli")
    parser.add_argument("--db", default="runs/qq-bot/memory.db")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", action="store_true",
                        help="只看报告（默认行为，显式写出来更清楚）")
    parser.add_argument("--half-life", type=float, default=30.0)
    parser.add_argument("--archive-after", type=int, default=120)
    parser.add_argument("--limit", type=int, default=12)
    args = parser.parse_args(argv)

    conn = db.connect(Path(args.db))
    rows = [dict(row) for row in conn.execute(
        "SELECT * FROM memory WHERE superseded_by=''")]
    current = {row["id"]: row.get("tier") or "hot" for row in rows}

    config = DecayConfig(half_life_days=args.half_life,
                         archive_after_days=args.archive_after)
    plan = make_plan(rows, config, current)

    print(f"活跃 {len(rows)} 条；{plan.render()}")
    for ident, old, new in plan.moves[:args.limit]:
        score = plan.scores.get(ident, 0)
        row = next((r for r in rows if r["id"] == ident), {})
        print(f"  {old:>7} → {new:<7} score={score:.2f}  "
              f"{str(row.get('key'))[:40]}")

    if args.apply and plan.moves:
        changed = apply_plan(conn, plan)
        log_plan(plan)
        print(f"\n已更新 {changed} 条")
    elif not args.apply:
        print("\n（只看了计划。确认后加 --apply）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
