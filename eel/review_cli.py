"""复习命令行：看有哪些到期、跑一轮。

```bash
python -m eel.review_cli --stats
python -m eel.review_cli --due
python -m eel.review_cli --run --light     # 只 touch，不调模型
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from . import db, review


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.review_cli")
    parser.add_argument("--db", default="runs/qq-bot/memory.db")
    parser.add_argument("--due", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--light", action="store_true",
                        help="轻复习：只 hits+1，不调模型")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--enqueue-all", action="store_true",
                        help="把所有活跃记忆放进复习队列")
    args = parser.parse_args(argv)

    conn = db.connect(Path(args.db))
    review.ensure_schema(conn)

    if args.enqueue_all:
        rows = conn.execute(
            "SELECT id FROM memory WHERE superseded_by=''").fetchall()
        for row in rows:
            review.enqueue(conn, row[0])
        print(f"已放入队列：{len(rows)} 条")
        return 0

    if args.due:
        items = review.due(conn, limit=args.limit)
        print(f"到期 {len(items)} 条")
        for item in items:
            row = conn.execute("SELECT key, value FROM memory WHERE id=?",
                               (item.memory_id,)).fetchone()
            key = row[0] if row else item.memory_id
            print(f"  box{item.box} 复习{item.reviews}次  {key}")
        return 0

    if args.run:
        items = review.due(conn, limit=args.limit)
        done = 0
        for item in items:
            row = conn.execute("SELECT key, value FROM memory WHERE id=?",
                               (item.memory_id,)).fetchone()
            if row is None:
                review.review(conn, item.memory_id, True)
                done += 1
                continue
            key, value = row[0], row[1]
            if args.light:
                box = review.review(conn, item.memory_id, True)
                db.touch(conn, item.memory_id)
                print(f"  轻复习 {key} → box{box}")
                done += 1
            else:
                print(f"  真回忆需要模型，未实现 —— 用 --light")
        print(f"完成 {done} 条")
        return 0

    print(review.stats(conn))
    return 0


if __name__ == "__main__":
    sys.exit(main())
