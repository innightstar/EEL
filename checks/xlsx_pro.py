"""大任务的独立验收：pandas 重算，且不 import `skills/`。

验收四条（少一条算失败）：

1. 四个 sheet 齐：明细 / 区域 / 品类 / 异常
2. 明细每行都有 name / category / margin（说明真的 join 过）
3. 区域与品类的汇总值与独立重算一致
4. 明细表头加粗（技能声明的"格式美化"）
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

SHEETS = {"明细", "区域", "品类", "异常"}


def expected(workdir: Path) -> tuple[pd.DataFrame, dict, dict, int]:
    sales = pd.read_csv(workdir / "sales.csv")
    products = pd.read_csv(workdir / "products.csv")

    sales["qty_num"] = pd.to_numeric(sales["qty"], errors="coerce")
    sales["price_num"] = pd.to_numeric(sales["price"], errors="coerce")
    bad_qty = sales["qty_num"].isna() | sales["price_num"].isna()
    sales = sales[~bad_qty].copy()
    dup = sales.duplicated(subset=["order_id"], keep="first")
    sales = sales[~dup].copy()

    merged = sales.merge(products, on="product_id", how="left", indicator=True)
    unknown = merged["_merge"] == "left_only"
    drops = int(bad_qty.sum()) + int(dup.sum()) + int(unknown.sum())
    merged = merged[~unknown].copy()

    merged["qty"] = merged["qty_num"].astype(int)
    merged["price"] = merged["price_num"].astype(float)
    merged["amount"] = merged["qty"] * merged["price"]
    merged["margin"] = merged["amount"] - merged["cost"] * merged["qty"]

    by_region = merged.groupby("region").agg(
        qty=("qty", "sum"), amount=("amount", "sum")).to_dict("index")
    by_cat = merged.groupby("category").agg(
        qty=("qty", "sum"), amount=("amount", "sum"),
        margin=("margin", "sum")).to_dict("index")
    return merged, by_region, by_cat, drops


def score(workdir: Path) -> tuple[float, str]:
    """分档得分（0..1），**不是全有全无**。

    全有全无的验收会让"补对了三步"和"什么都没做"看起来一样，于是进化在
    "必须凑齐"的任务上永远迈不出第一步。这里按五档给分：sheet 齐、join 列、
    区域数、品类数+毛利、异常与格式。
    """
    from openpyxl import load_workbook

    out = workdir / "report.xlsx"
    if not out.exists():
        return 0.0, "report.xlsx 不存在"
    want_rows, want_region, want_cat, want_drops = expected(workdir)

    got_score = 0.0
    notes: list[str] = []
    wb = load_workbook(out)
    try:
        names = set(wb.sheetnames)
        if SHEETS <= names:
            got_score += 0.2
            notes.append("四页齐")
        else:
            notes.append(f"缺 {sorted(SHEETS - names)}")

        detail = wb["明细"] if "明细" in names else None
        header = [c.value for c in detail[1]] if detail is not None else []
        if all(h in header for h in ("name", "category", "margin")):
            got_score += 0.2
            notes.append("已完成 join")
        else:
            notes.append("明细缺 join 列")

        if "区域" in names:
            region = {r[0]: (r[1], float(r[2]))
                      for r in wb["区域"].iter_rows(min_row=2, values_only=True)}
            ok_region = set(region) == set(want_region) and all(
                int(region[k][0]) == int(v["qty"])
                and abs(region[k][1] - float(v["amount"])) <= 1e-6
                for k, v in want_region.items())
        else:
            region, ok_region = {}, False
        got_score += 0.2 if ok_region else 0.0
        notes.append("区域数正确" if ok_region else "区域数不符")

        if "品类" in names:
            cat = {r[0]: (r[1], float(r[2]), float(r[3]))
                   for r in wb["品类"].iter_rows(min_row=2, values_only=True)}
            ok_cat = set(cat) == set(want_cat) and all(
                int(cat[k][0]) == int(v["qty"])
                and abs(cat[k][2] - float(v["margin"])) <= 1e-6
                for k, v in want_cat.items())
        else:
            ok_cat = False
        got_score += 0.2 if ok_cat else 0.0
        notes.append("品类与毛利正确" if ok_cat else "品类/毛利不符")

        got_drops = max(0, wb["异常"].max_row - 1) if "异常" in names else -1
        bold = bool(detail["A1"].font.bold) if detail is not None else False
        ok_tail = got_drops == want_drops and bold
        got_score += 0.2 if ok_tail else 0.0
        notes.append("异常与格式正确" if ok_tail else f"异常 {got_drops}/{want_drops} 或表头未加粗")
    finally:
        wb.close()
    return round(got_score, 2), "；".join(notes)


def check(workdir: Path) -> tuple[bool, str]:
    from openpyxl import load_workbook

    out = workdir / "report.xlsx"
    if not out.exists():
        return False, "report.xlsx 不存在"
    want_rows, want_region, want_cat, want_drops = expected(workdir)

    wb = load_workbook(out)
    try:
        names = set(wb.sheetnames)
        if SHEETS - names:
            return False, f"缺 sheet：{sorted(SHEETS - names)}"

        detail = wb["明细"]
        header = [c.value for c in detail[1]]
        if not all(h in header for h in ("name", "category", "margin")):
            return False, f"明细缺列：{header}"
        if not detail["A1"].font.bold:
            return False, "明细表头没有加粗（格式美化未做）"

        got_region = {r[0]: (r[1], float(r[2]))
                      for r in wb["区域"].iter_rows(min_row=2, values_only=True)}
        got_cat = {r[0]: (r[1], float(r[2]), float(r[3]))
                   for r in wb["品类"].iter_rows(min_row=2, values_only=True)}
        got_drops = max(0, wb["异常"].max_row - 1)
    finally:
        wb.close()

    if set(got_region) != set(want_region):
        return False, f"区域不符：{sorted(got_region)} vs {sorted(want_region)}"
    for k, v in want_region.items():
        qty, amount = got_region[k]
        if int(qty) != int(v["qty"]) or abs(amount - float(v["amount"])) > 1e-6:
            return False, f"区域 {k}: {qty}/{amount} != {v['qty']}/{v['amount']}"

    if set(got_cat) != set(want_cat):
        return False, f"品类不符：{sorted(got_cat)} vs {sorted(want_cat)}"
    for k, v in want_cat.items():
        qty, amount, margin = got_cat[k]
        if int(qty) != int(v["qty"]) or abs(amount - float(v["amount"])) > 1e-6:
            return False, f"品类 {k} 数量/金额不符"
        if abs(margin - float(v["margin"])) > 1e-6:
            return False, f"品类 {k} 毛利不符：{margin} != {v['margin']}"

    if got_drops != want_drops:
        return False, f"异常页 {got_drops} 行，期望 {want_drops}"

    return True, (f"明细 {len(want_rows)} 行，区域 {len(got_region)}，"
                  f"品类 {len(got_cat)}，异常 {got_drops}，表头加粗")
