"""检索负载日志：先记查询，再谈索引。

## 为什么现在不建索引

索引的好坏完全取决于**查询长什么样**：

- 如果九成查询是"同类任务、按句柄精确匹配"，那结构索引（句柄→生产者）就够了，
  向量库是过度设计；
- 如果九成查询是"新任务类、给一段描述"，那才是嵌入检索的主场；
- 如果大多数命中都被丢弃（取回 5 条用了 0 条），问题不在索引而在**过滤太松**。

在这三种情况里，**索引的形态完全不同**。没有负载数据就动手，等于赌。

## 所以先记这个

每次检索记一条：查了什么、取回什么、最后用了什么、结果如何。
它不预设任何索引方案，但能在任务量起来之后回答：

| 指标 | 决定什么 |
|---|---|
| `cold_start_ratio` | 嵌入检索是不是必需 |
| `zero_hit_ratio` | 是索引不够，还是资产本来就没有 |
| `top1_used_ratio` | 排序是否已经够用（够用就别上向量） |
| `unused_ratio` | 取回 k 条用了几条 → k 该多大、过滤该多严 |
| 被过滤原因分布 | 结构过滤是否挡住了本该取回的资产 |

字段刻意记少：查询文本只记长度与词元数，不记原文（避免日志变成第二份数据）。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .retrieve import Hit, Query


@dataclass
class Record:
    task_class: str
    strict_phase: bool
    available_n: int
    text_len: int
    hits: list[tuple[str, float]]
    chosen: str | None = None
    outcome: str = ""
    note: str = ""
    at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"task_class": self.task_class, "strict_phase": self.strict_phase,
                "available_n": self.available_n, "text_len": self.text_len,
                "hits": [list(h) for h in self.hits], "chosen": self.chosen,
                "outcome": self.outcome, "note": self.note, "at": self.at}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Record":
        return cls(task_class=str(raw.get("task_class", "")),
                   strict_phase=bool(raw.get("strict_phase", True)),
                   available_n=int(raw.get("available_n") or 0),
                   text_len=int(raw.get("text_len") or 0),
                   hits=[(str(h[0]), float(h[1])) for h in raw.get("hits") or []],
                   chosen=raw.get("chosen"),
                   outcome=str(raw.get("outcome") or ""),
                   note=str(raw.get("note") or ""),
                   at=str(raw.get("at") or ""))


class QueryLog:
    """只追加的 jsonl。半行（进程被强杀）跳过，不影响已有记录。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rows: list[Record] = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    self.rows.append(Record.from_dict(json.loads(line)))
                except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                    continue

    def append(self, query: Query, hits: Iterable[Hit], *,
               chosen: str | None = None, outcome: str = "",
               note: str = "") -> Record:
        rec = Record(task_class=query.task_class,
                     strict_phase=query.strict_phase,
                     available_n=len(query.available),
                     text_len=len(query.text or ""),
                     hits=[(h.asset_id, round(h.score, 4)) for h in hits],
                     chosen=chosen, outcome=outcome, note=note,
                     at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        self.rows.append(rec)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
        return rec

    # ---- 统计 ----
    def summary(self) -> dict[str, Any]:
        n = len(self.rows)
        if n == 0:
            return {"n": 0}
        zero = sum(1 for r in self.rows if not r.hits)
        cold = sum(1 for r in self.rows if not r.strict_phase)
        chosen = [r for r in self.rows if r.chosen]
        top1 = sum(1 for r in chosen if r.hits and r.chosen == r.hits[0][0])
        # 逐条统计"取回过的 (查询, 资产)"里有多少没被采用。
        # Record 不可哈希，所以用下标当键。
        used = {r.chosen for r in chosen}
        returned = [(i, h[0]) for i, r in enumerate(self.rows) for h in r.hits]
        unused = sum(1 for _, aid in returned if aid not in used)
        by_class: dict[str, int] = {}
        for r in self.rows:
            by_class[r.task_class] = by_class.get(r.task_class, 0) + 1
        return {
            "n": n,
            "cold_start_ratio": cold / n,
            "zero_hit_ratio": zero / n,
            "top1_used_ratio": (top1 / len(chosen)) if chosen else None,
            "unused_ratio": (unused / len(returned)) if returned else None,
            "mean_hits": sum(len(r.hits) for r in self.rows) / n,
            "by_class": by_class,
        }

    def describe(self) -> str:
        s = self.summary()
        if not s["n"]:
            return "还没有查询记录"
        parts = [f"{s['n']} 次查询",
                 f"冷启动 {s['cold_start_ratio']:.0%}",
                 f"零命中 {s['zero_hit_ratio']:.0%}",
                 f"平均取回 {s['mean_hits']:.1f} 条"]
        if s["top1_used_ratio"] is not None:
            parts.append(f"用了第一条 {s['top1_used_ratio']:.0%}")
        if s["unused_ratio"] is not None:
            parts.append(f"未被使用 {s['unused_ratio']:.0%}")
        return "，".join(parts)


def decide_next(summary: dict[str, Any]) -> str:
    """按负载给出"下一步该做什么基建"的建议——**不预设**，让数据说话。"""
    if not summary.get("n"):
        return "先积累查询记录；没有负载不做索引决策"
    if summary["n"] < 30:
        return f"样本太少（{summary['n']} 次），继续积累到 30+ 再判断"
    if summary["zero_hit_ratio"] >= 0.3:
        return "零命中偏高：优先补资产或放宽结构过滤，而不是换索引"
    if summary["cold_start_ratio"] >= 0.4:
        return "冷启动占比较高：嵌入检索开始有意义"
    if (summary.get("top1_used_ratio") or 0) >= 0.8:
        return "第一条几乎总被采用：排序已够用，先别上向量索引"
    return "命中多但采用率低：问题在过滤太松，先收紧结构约束"
