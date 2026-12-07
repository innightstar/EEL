"""同一任务的三条实现路径：pandas / stdlib / SQL。

"外部环境优化空间大"要能被检验，就需要**同一任务的多条真实现**，在同一份输入、
同一份冻结基准、同一个验收下对照（G3）。

三条链共享同一个**显式清洗步骤**（`clean_csv`），只比"聚合 + 写出"这一段：

```
clean_csv ──┬─ pandas_report              （一步做完聚合+写出）
            ├─ stdlib_aggregate → chains_write
            └─ sql_report       → chains_write
```

为什么清洗必须单独成步：三条链都是**严格**的（G1），脏值直接报错。
把清洗藏进任一条链里，其余两条就会因为"没洗"而失败——
那样的对照比的不是工具，是"谁偷偷兜底了"。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from eel.tools import StepOutcome, Toolbox

COLUMNS = ["region", "product", "qty", "price"]


def _int(value: Any) -> int:
    text = str(value if value is not None else "").strip()
    if not text:
        raise ValueError("空值不是合法数量")
    return int(text)


def _float(value: Any) -> float:
    text = str(value if value is not None else "").strip()
    if not text:
        raise ValueError("空值不是合法单价")
    return float(text)


# ---------------------------------------------------------------- 显式清洗
def clean_csv(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    """丢弃脏行与重复键，写出 `sales.clean.csv`，并记录丢了多少。

    这一步是**显式**的：丢了几行必须写进 state，后续任何环节都能看见。
    """
    src = Path(state["workdir"]) / "sales.csv"
    if not src.exists():
        return StepOutcome(False, f"没有 {src.name}")
    out = Path(state["workdir"]) / "sales.clean.csv"
    kept: list[list[str]] = []
    seen: set[tuple[str, str]] = set()
    dropped = 0
    try:
        with src.open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
            if missing:
                return StepOutcome(False, f"缺列：{missing}")
            for raw in reader:
                try:
                    _int(raw["qty"])
                    _float(raw["price"])
                except ValueError:
                    dropped += 1
                    continue
                key = (raw["region"], raw["product"])
                if key in seen:
                    dropped += 1
                    continue
                seen.add(key)
                kept.append([raw["region"], raw["product"],
                             raw["qty"].strip(), raw["price"].strip()])
    except OSError as exc:
        return StepOutcome(False, f"读取失败：{exc}")

    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        writer.writerows(kept)
    state["clean"] = str(out)
    state["dropped"] = dropped
    return StepOutcome(bool(kept), f"保留 {len(kept)} 行，丢弃 {dropped} 行")


def _clean_path(state: dict[str, Any]) -> Path:
    path = state.get("clean")
    return Path(path) if path else None


# ---------------------------------------------------------------- A. pandas
def pandas_report(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    """一步做完「读 + 聚合 + 写出」。步骤最少，但三件事压在一个工具里。"""
    import pandas as pd

    src = _clean_path(state)
    if src is None or not src.exists():
        return StepOutcome(False, "缺少清洗后的数据")
    try:
        df = pd.read_csv(src, dtype={"qty": int, "price": float})
    except Exception as exc:
        return StepOutcome(False, f"读取失败：{exc}")
    df["amount"] = df["qty"] * df["price"]
    agg = (df.groupby("region", as_index=False)[["qty", "amount"]]
             .sum().sort_values("region"))
    out = Path(state["workdir"]) / "report.xlsx"
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df[COLUMNS + ["amount"]].to_excel(writer, sheet_name="明细", index=False)
        agg.to_excel(writer, sheet_name="汇总", index=False)
    state["report"] = str(out)
    return StepOutcome(out.exists(), f"{len(df)} 行")


# ---------------------------------------------------------------- B. stdlib
def stdlib_aggregate(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    """纯 stdlib：csv 读 + dict 聚合。零依赖，但聚合是手写的。"""
    src = _clean_path(state)
    if src is None or not src.exists():
        return StepOutcome(False, "缺少清洗后的数据")
    rows: list[dict[str, Any]] = []
    agg: dict[str, dict[str, float]] = {}
    with src.open(encoding="utf-8", newline="") as fh:
        for raw in csv.DictReader(fh):
            qty = _int(raw["qty"])
            price = _float(raw["price"])
            amount = qty * price
            rows.append({"region": raw["region"], "product": raw["product"],
                         "qty": qty, "price": price, "amount": amount})
            bucket = agg.setdefault(raw["region"], {"qty": 0, "amount": 0.0})
            bucket["qty"] += qty
            bucket["amount"] += amount
    state["rows"] = rows
    state["summary"] = agg
    return StepOutcome(bool(rows), f"{len(rows)} 行，{len(agg)} 区域")


# ---------------------------------------------------------------- C. SQL
def sql_report(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    """sqlite3 建表 + SQL 聚合 + GROUP BY。表达力最强，多一次建表。"""
    import sqlite3

    src = _clean_path(state)
    if src is None or not src.exists():
        return StepOutcome(False, "缺少清洗后的数据")
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE sales (region TEXT, product TEXT, "
                     "qty INTEGER, price REAL)")
        with src.open(encoding="utf-8", newline="") as fh:
            payload = [(raw["region"], raw["product"],
                        _int(raw["qty"]), _float(raw["price"]))
                       for raw in csv.DictReader(fh)]
        conn.executemany("INSERT INTO sales VALUES (?,?,?,?)", payload)
        rows = conn.execute(
            "SELECT region, product, qty, price, qty*price AS amount "
            "FROM sales ORDER BY rowid").fetchall()
        agg = conn.execute(
            "SELECT region, SUM(qty), SUM(qty*price) FROM sales "
            "GROUP BY region ORDER BY region").fetchall()
    finally:
        conn.close()
    state["rows"] = [{"region": r[0], "product": r[1], "qty": r[2],
                      "price": r[3], "amount": r[4]} for r in rows]
    state["summary"] = {r[0]: {"qty": r[1], "amount": r[2]} for r in agg}
    return StepOutcome(bool(rows), f"{len(rows)} 行（SQL）")


# ---------------------------------------------------------------- 共用写出
def chains_write(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    """把 rows + summary 写成两页。三条链共用，保证对照公平。"""
    from openpyxl import Workbook

    rows = state.get("rows")
    summary = state.get("summary")
    if rows is None or summary is None:
        return StepOutcome(False, "缺少 rows 或 summary")
    wb = Workbook()
    detail = wb.active
    detail.title = "明细"
    detail.append(COLUMNS + ["amount"])
    for r in rows:
        detail.append([r["region"], r["product"], r["qty"], r["price"], r["amount"]])
    agg = wb.create_sheet("汇总")
    agg.append(["region", "qty", "amount"])
    for region in sorted(summary):
        bucket = summary[region]
        agg.append([region, bucket["qty"], bucket["amount"]])
    out = Path(state["workdir"]) / "report.xlsx"
    wb.save(out)
    state["report"] = str(out)
    return StepOutcome(out.exists(), str(out))


def register(box: Toolbox) -> Toolbox:
    box.register("clean_csv", clean_csv)
    box.register("pandas_report", pandas_report)
    box.register("stdlib_aggregate", stdlib_aggregate)
    box.register("sql_report", sql_report)
    box.register("chains_write", chains_write)
    return box
