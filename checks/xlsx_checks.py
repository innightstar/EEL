"""评价侧的独立实现：**用 pandas，且不 import `skills/`**。

为什么必须独立：如果评价器复用被评对象的清洗函数，规则写错了两边会一起错，
评价就变成自评。这里刻意用另一条代码路径（pandas 的向量化清洗）重算一遍。

规约（与教师声明一致，但代码独立实现）：

- 丢弃 qty 或 price 缺失/非数字的行
- 按 (region, product) 去重，保留首条
- 明细 = 清洗后全部行；汇总 = 每 region 的 qty 合计与 amount(qty*price) 合计
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd


def expected(src: Path) -> tuple[list[dict], dict[str, dict[str, float]]]:
    """按规约独立算出期望的明细与汇总。"""
    df = pd.read_csv(src)
    df["qty"] = pd.to_numeric(df["qty"], errors="coerce")
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df = df.dropna(subset=["qty", "price"])
    df = df.drop_duplicates(subset=["region", "product"], keep="first")
    df = df.astype({"qty": int})
    df["amount"] = df["qty"] * df["price"]
    detail = df[["region", "product", "qty", "price", "amount"]].to_dict("records")
    grouped = df.groupby("region").agg(qty=("qty", "sum"), amount=("amount", "sum"))
    summary = {str(r): {"qty": float(row.qty), "amount": float(row.amount)}
               for r, row in grouped.iterrows()}
    return detail, summary


def check_report(workdir: Path) -> tuple[bool, str]:
    """打开文件核对。不采信任何自述。"""
    from openpyxl import load_workbook

    out = workdir / "report.xlsx"
    if not out.exists():
        return False, "report.xlsx 不存在"
    want_detail, want_summary = expected(workdir / "sales.csv")

    wb = load_workbook(out, read_only=True)
    try:
        if {"明细", "汇总"} - set(wb.sheetnames):
            return False, f"缺 sheet：{wb.sheetnames}"
        got_detail = [r for r in wb["明细"].iter_rows(min_row=2, values_only=True)]
        if len(got_detail) != len(want_detail):
            return False, f"明细行数 {len(got_detail)} != {len(want_detail)}"
        got = {}
        for row in wb["汇总"].iter_rows(min_row=2, values_only=True):
            got[str(row[0])] = (float(row[1]), float(row[2]))
    finally:
        wb.close()

    if set(got) != set(want_summary):
        return False, f"汇总区域 {sorted(got)} != {sorted(want_summary)}"
    for region, (qty, amount) in got.items():
        exp = want_summary[region]
        if qty != exp["qty"] or abs(amount - exp["amount"]) > 1e-6:
            return False, f"{region}: {qty}/{amount} != {exp['qty']}/{exp['amount']}"
    return True, f"明细 {len(got_detail)} 行，汇总 {len(got)} 区域，数值一致"


def check_chart(workdir: Path) -> tuple[bool, str]:
    """图表技能的验收：汇总数值 + 确实存在图对象。"""
    ok, why = check_report(workdir)
    if not ok:
        return ok, why
    from openpyxl import load_workbook

    wb = load_workbook(workdir / "report.xlsx")
    try:
        charts = len(getattr(wb["汇总"], "_charts", []))
    finally:
        wb.close()
    if charts < 1:
        return False, "汇总页没有图表对象"
    return True, f"{why}，图表 {charts} 个"
