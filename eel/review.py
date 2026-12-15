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




IMPORTANCE = {
    "constraint": 2.0,   # 硬约束最该记住
    "fact": 1.5,
    "entity": 1.2,
    "preference": 1.0,
    "decision": 1.3,
}


def importance(record: dict[str, Any]) -> float:
    """这条值不值得真考一次：种类权重 × 置信度。"""
    kind = str(record.get("kind") or "fact")
    weight = IMPORTANCE.get(kind, 1.0)
    try:
        confidence = float(record.get("confidence") or 0.5)
    except (TypeError, ValueError):
        confidence = 0.5
    return weight * confidence


def pick_for_real(conn: sqlite3.Connection, now: float | None = None,
                  limit: int = 2) -> list[Due]:
    """从到期的条目里按重要度挑几条做真回忆。"""
    items = due(conn, now, limit=50)
    scored: list[tuple[float, Due]] = []
    for item in items:
        row = conn.execute("SELECT kind, confidence FROM memory WHERE id=?",
                           (item.memory_id,)).fetchone()
        if row is None:
            continue
        scored.append((importance({"kind": row[0], "confidence": row[1]}),
                       item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:limit]]


def recall(conn: sqlite3.Connection, memory_id: str, ask: Any,
           now: float | None = None,
           gap_path: str = "runs/gaps.jsonl") -> dict[str, Any]:
    """真回忆：藏住 value，让模型凭 key 回忆，再比对。

    失败不只是"掉回 box 0"，还要登记成缺口——这样探索会去补，
    形成"忘了 → 再学"的闭环。
    """
    now = now or time.time()
    row = conn.execute("SELECT key, value, kind FROM memory WHERE id=?",
                       (memory_id,)).fetchone()
    if row is None:
        return {"ok": False, "reason": "记忆不存在"}
    key, expected, kind = row[0], row[1], row[2]

    try:
        recalled = ask(recall_prompt(key)) or ""
    except Exception as exc:
        return {"ok": False, "reason": f"回忆调用失败：{exc}"}

    passed = judge(recalled, expected)
    box = review(conn, memory_id, passed, now)
    if passed:
        try:
            from .decay import touch

            touch(conn, memory_id, now)
        except Exception:
            pass
        return {"ok": True, "passed": True, "box": box,
                "recalled": recalled[:120], "key": key}

    # 忘了：登记缺口，让探索去补
    try:
        from .explore import record_gap

        record_gap("我不记得了", f"复查失败：{key} 的内容是什么", gap_path)
    except Exception:
        pass
    return {"ok": True, "passed": False, "box": box,
            "recalled": recalled[:120], "key": key,
            "expected": str(expected)[:120]}


def natural_question(key: str) -> str:
    """把 key 变成人话。

    `fact/夜航技术栈与部署位置` 这种写法直接拿去问，模型会答
    "我不确定你指哪条记录"——它不知道这是"你自己记的东西"。
    """
    text = str(key or "").strip()
    for prefix in ("person/", "topic/", "fact/", "pref/", "constraint/"):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    text = text.replace("/", " ").replace("：", " ").replace(":", " ")
    return " ".join(text.split())




def retrieval_review(conn: sqlite3.Connection, memory_id: str,
                     topk: int = 5,
                     gap_path: str = "runs/gaps.jsonl") -> dict[str, Any]:
    """检索测试：这条记录还找得回来吗？

    ## 为什么不用"凭记忆回答"

    我最初做的"真回忆"是让模型凭 key 回答 value。实测 1/3 通过，
    失败的回复都是"我不确定，我不记得"——**这不是它记性差，是设计错了**：
    它没有把记忆存在权重里，事实在外部库里。让它"凭记忆"回答，
    等于让人闭着眼睛背一本没读过的书。

    对外部记忆系统，真正该测的是"**检索还找得回来吗**"：

    1. 用 key 的自然问句去检索
    2. 目标记录是否出现在 top-k
    3. 出现 → 算记住（box+1）；没出现 → 算丢了（box 归零 + 登记缺口）

    这个测试**不花 token**，而且测的正是我们实际依赖的东西。
    """
    from . import db as _db

    row = conn.execute("SELECT key, value FROM memory WHERE id=?",
                       (memory_id,)).fetchone()
    if row is None:
        return {"ok": False, "reason": "记忆不存在"}
    key, value = row[0], row[1]
    query = natural_question(key)

    try:
        hits = _db.search(conn, query, limit=topk)
    except Exception as exc:
        return {"ok": False, "reason": f"检索失败：{exc}"}

    found = any(str(hit.get("id")) == memory_id for hit in hits)
    box = review(conn, memory_id, found)
    if found:
        try:
            from .decay import touch

            touch(conn, memory_id)
        except Exception:
            pass
        return {"ok": True, "found": True, "box": box, "key": key,
                "rank": next((i + 1 for i, hit in enumerate(hits)
                              if str(hit.get("id")) == memory_id), 0)}

    try:
        from .explore import record_gap

        record_gap("我不记得了", f"检索失败：{key} 的内容是什么", gap_path)
    except Exception:
        pass
    return {"ok": True, "found": False, "box": box, "key": key,
            "expected": str(value)[:120]}


def recall_prompt(key: str) -> str:
    """真回忆用的提示：只给问题，不给答案。"""
    question = natural_question(key)
    return (f"凭你自己的记忆回答（不要查资料、不要上网）："
            f"关于「{question}」，你记得的具体内容是什么？\n"
            f"只写你确信的部分；不确定就直说「不确定」或「不记得」。不要编。")


def judge(recalled: str, expected: str) -> bool:
    """回忆是否算过：关键词重合够高就算（不做语义判断）。"""
    from .memory import _bigrams

    left = _bigrams(recalled or "")
    right = _bigrams(expected or "")
    if not left or not right:
        return False
    overlap = len(left & right) / len(right)
    return overlap >= 0.4
