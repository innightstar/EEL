"""一次性基准生成器：按**任务原始定义**直接算出应有产物并冻结。

为什么不能"每次跑都重算期望值"：那样 EEL 的实现和期望值的实现会一起漂移
（改了一处规则，两边同时改，永远一致）。基准必须**冻结成文件**，之后只读不写，
对照才有意义。

这里刻意**不用任何项目内的辅助函数**（不 import skills/、不 import checks/、
不用 pandas）——纯 csv + 手写聚合，一份"如果让人手工做会怎么写"的参考实现。
基准的可信度来自它可以被人逐行读懂，而不是来自它复用了谁的代码。
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "fixtures" / "golden"

# 与 specs/tasks 里声明的输入一致
DATASETS = {
    "clean": [["east", "a", "2", "10"], ["east", "b", "1", "30"], ["west", "a", "5", "10"]],
    "messy": [["east", "a", "2", "10"], ["east", "b", "", "30"],
              ["west", "a", "x", "10"], ["west", "b", "4", "5"]],
}


def reference_rows(rows: list[list[str]]) -> list[dict]:
    """任务定义里的清洗与聚合，手写一遍。

    规则（来自任务声明）：丢弃 qty/price 非数字的行；按 (region,product) 去重取首条。
    """
    cleaned: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for region, product, qty, price in rows:
        try:
            q = int(qty)
            p = float(price)
        except ValueError:
            continue
        key = (region, product)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({"region": region, "product": product, "qty": q,
                        "price": p, "amount": q * p})
    return cleaned


def reference_report(cleaned: list[dict]) -> dict:
    agg: dict[str, list[float]] = {}
    for row in cleaned:
        bucket = agg.setdefault(row["region"], [0, 0.0])
        bucket[0] += row["qty"]
        bucket[1] += row["amount"]
    return {
        "明细": [["region", "product", "qty", "price", "amount"]]
                + [[r["region"], r["product"], r["qty"], r["price"], r["amount"]]
                   for r in cleaned],
        "汇总": [["region", "qty", "amount"]]
                + [[k, v[0], v[1]] for k, v in sorted(agg.items())],
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    made = 0
    for name, rows in DATASETS.items():
        golden = reference_report(reference_rows(rows))
        path = OUT / f"report-{name}.json"
        path.write_text(json.dumps({"family": "report", "dataset": name,
                                    "sheets": golden},
                                   ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        made += 1
        print(f"  {path.relative_to(ROOT)}  明细 {len(golden['明细']) - 1} 行，"
              f"汇总 {len(golden['汇总']) - 1} 区域")
    print(f"冻结 {made} 份基准")


if __name__ == "__main__":
    main()
