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
from .decay import touch as decay_touch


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
    parser.add_argument("--real", type=int, default=0,
                        help="检索测试 N 条（按重要度挑，不花 token）")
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
        if args.real:
            picked = review.pick_for_real(conn, limit=args.real)
            for item in picked:
                outcome = review.retrieval_review(conn, item.memory_id)
                if not outcome.get("ok"):
                    print(f"  跳过：{outcome.get('reason')}")
                    continue
                if outcome["found"]:
                    print(f"  ✅ 找得回 {outcome['key']} "
                          f"（第 {outcome['rank']} 位）→ box{outcome['box']}")
                else:
                    print(f"  ❌ 找不回 {outcome['key']} → box{outcome['box']}")
            return 0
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
                decay_touch(conn, item.memory_id)
                print(f"  轻复习 {key} → box{box}")
                done += 1
            else:
                # 真回忆：藏住 value，让它凭 key 回忆
                from integrations.deepseek import make_caller

                outcome = review.recall(conn, item.memory_id,
                                        make_caller())
                if not outcome.get("ok"):
                    print(f"  跳过 {key}：{outcome.get('reason')}")
                    continue
                mark = "✅ 记得" if outcome["passed"] else "❌ 忘了"
                print(f"  {mark} {key} → box{outcome['box']}")
                if not outcome["passed"]:
                    print(f"      它答：{outcome.get('recalled', '')[:80]}")
                    print(f"      原值：{outcome.get('expected', '')[:80]}")
                done += 1
        print(f"完成 {done} 条")
        return 0

    print(review.stats(conn))
    return 0


if __name__ == "__main__":
    sys.exit(main())
