"""间隔重复：学过的条目按 1/3/7/21/60 天回访。

## 为什么

不复习的记忆会按半衰期衰减，最后沉到 cold。而"复习一次"的成本极低——
它把 `hits` 加一，衰减公式里的强化项就把这条记忆拉回热区。

这就是人的遗忘曲线对策：**在快忘的时候看一眼**，比一次性背十遍有效。

## 两档复习

| 档 | 做什么 | 成本 |
|---|---|---|
| **轻复习**（默认） | `hits+1`，条目回温 | 0 token |
| **真回忆**（可选） | 藏住 value，让模型凭 key 回忆，再比对 | 1 次小调用 |

轻复习诚实地说**不是回忆测试**——它只证明"这条还在库里"。
真回忆才是检验，但每次要花 token，所以限量。

## 盒子模型（Leitner）

```
box 0 → 1 天
box 1 → 3 天
box 2 → 7 天
box 3 → 21 天
box 4 → 60 天（封顶）
```

回忆失败 → 掉回 box 0，明天再来。
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Any

SCHEDULE_DAYS = (1, 3, 7, 21, 60)
MAX_BOX = len(SCHEDULE_DAYS) - 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS review (
    memory_id TEXT PRIMARY KEY,
    box INTEGER DEFAULT 0,
    due_at REAL DEFAULT 0,
    reviews INTEGER DEFAULT 0,
    last_result TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_review_due ON review(due_at);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def enqueue(conn: sqlite3.Connection, memory_id: str,
            now: float | None = None, box: int = 0) -> None:
    """把一条记忆放进复习队列：box 0，下次 1 天后。"""
    ensure_schema(conn)
    now = now or time.time()
    due = now + SCHEDULE_DAYS[box] * 86400
    conn.execute(
        "INSERT OR IGNORE INTO review(memory_id, box, due_at, reviews, "
        "last_result, updated_at) VALUES(?,?,?,0,'',?)",
        (memory_id, box, due, _now()))
    conn.commit()


@dataclass
class Due:
    memory_id: str
    box: int
    due_at: float
    reviews: int

    def to_dict(self) -> dict[str, Any]:
        return {"memory_id": self.memory_id, "box": self.box,
                "due_at": self.due_at, "reviews": self.reviews}


def due(conn: sqlite3.Connection, now: float | None = None,
        limit: int = 5) -> list[Due]:
    ensure_schema(conn)
    now = now or time.time()
    rows = conn.execute(
        "SELECT memory_id, box, due_at, reviews FROM review "
        "WHERE due_at <= ? ORDER BY due_at LIMIT ?", (now, limit)).fetchall()
    return [Due(memory_id=row[0], box=int(row[1]), due_at=float(row[2]),
                reviews=int(row[3])) for row in rows]


def next_interval_days(box: int) -> int:
    return SCHEDULE_DAYS[min(MAX_BOX, max(0, box))]


def review(conn: sqlite3.Connection, memory_id: str, success: bool,
           now: float | None = None) -> int:
    """复习一次：成功进一格，失败退回 box 0。返回新 box。"""
    ensure_schema(conn)
    now = now or time.time()
    row = conn.execute("SELECT box, reviews FROM review WHERE memory_id=?",
                       (memory_id,)).fetchone()
    if row is None:
        box, reviews = 0, 0
    else:
        box, reviews = int(row[0]), int(row[1])
    box = min(MAX_BOX, box + 1) if success else 0
    due_at = now + SCHEDULE_DAYS[box] * 86400
    conn.execute(
        "INSERT OR REPLACE INTO review(memory_id, box, due_at, reviews, "
        "last_result, updated_at) VALUES(?,?,?,?,?,?)",
        (memory_id, box, due_at, reviews + 1,
         "pass" if success else "fail", _now()))
    conn.commit()
    return box


def stats(conn: sqlite3.Connection, now: float | None = None) -> dict[str, int]:
    ensure_schema(conn)
    now = now or time.time()
    total = conn.execute("SELECT COUNT(*) FROM review").fetchone()[0]
    pending = conn.execute("SELECT COUNT(*) FROM review WHERE due_at <= ?",
                           (now,)).fetchone()[0]
    boxes = {f"box{box}": count for box, count in conn.execute(
        "SELECT box, COUNT(*) FROM review GROUP BY box")}
    return {"tracked": total, "due_now": pending, **boxes}


def recall_prompt(key: str) -> str:
    """真回忆用的提示：只给 key，不给 value。"""
    return (f"不看资料，凭记忆回答：关于「{key}」，你记得的具体内容是什么？\n"
            f"只写你确信的部分；不确定就说「不确定」。不要编。")


def judge(recalled: str, expected: str) -> bool:
    """回忆是否算过：关键词重合够高就算（不做语义判断）。"""
    from .memory import _bigrams

    left = _bigrams(recalled or "")
    right = _bigrams(expected or "")
    if not left or not right:
        return False
    overlap = len(left & right) / len(right)
    return overlap >= 0.4
