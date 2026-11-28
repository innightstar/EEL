"""大任务：多表 join + 二级聚合 + 异常页 + 格式。

和之前的小任务的区别：**起点解不了**。

- 输入是两张表（sales + products），要 join 才有成本和毛利；
- 汇总要两级（区域、品类），不是一次 groupby；
- 被丢弃的行要单独进「异常」页，不能静默消失；
- 明细页表头要加粗（技能声明里的"格式美化"）。

这些都是**平台已有的工具能力**，但"什么时候该用、按什么顺序用"属于知识——
要靠进化（外部提案 + 裁决）加进去。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from eel.tools import StepOutcome, Toolbox

SALES_COLUMNS = ["order_id", "region", "city", "product_id", "qty", "price"]
PRODUCT_COLUMNS = ["product_id", "name", "category", "cost"]

DATASETS: dict[str, tuple[list[list[str]], list[list[str]]]] = {
    "clean": (
        [["o1", "east", "hz", "p1", "2", "10"],
         ["o2", "east", "nb", "p2", "1", "30"],
         ["o3", "west", "cd", "p1", "5", "10"]],
        [["p1", "螺丝", "五金", "4"], ["p2", "面板", "电子", "20"]],
    ),
    "messy": (
        [["o1", "east", "hz", "p1", "2", "10"],
         ["o2", "east", "nb", "", "30"],      # qty 空
         ["o3", "west", "cd", "p9", "5", "10"],  # 未知 product
         ["o4", "west", "cd", "p2", "3", "30"],
         ["o4", "west", "cd", "p2", "3", "30"]],  # 重复 order
        [["p1", "螺丝", "五金", "4"], ["p2", "面板", "电子", "20"]],
    ),
}


def make_inputs(root: Path, name: str) -> Path:
    import shutil

    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    sales, products = DATASETS[name]
    with (root / "sales.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(SALES_COLUMNS)
        w.writerows(sales)
    with (root / "products.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(PRODUCT_COLUMNS)
        w.writerows(products)
    return root


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def register(box: Toolbox) -> Toolbox:
    # ---- 起点已有的能力（来自简单技能的流） ----
    def csv_load(state, args):
        state["raw"] = _read(Path(state["workdir"]) / "sales.csv")
        return StepOutcome(True, f"{len(state['raw'])} 行")

    def data_validate(state, args):
        rows, dropped = [], []
        seen = set()
        for row in state.get("raw") or []:
            try:
                qty = int(row["qty"]); price = float(row["price"])
            except (KeyError, TypeError, ValueError):
                dropped.append({**row, "reason": "数量/单价非法"})
                continue
            if row["order_id"] in seen:
                dropped.append({**row, "reason": "重复订单"})
                continue
            seen.add(row["order_id"])
            rows.append({**row, "qty": qty, "price": price,
                         "amount": qty * price})
        state["rows"] = rows
        state["dropped"] = dropped
        state["valid"] = len(rows) > 0
        return StepOutcome(bool(rows), f"有效 {len(rows)} 行，异常 {len(dropped)}")

    def pivot(state, args):
        rows = state.get("rows")
        if rows is None:
            return StepOutcome(False, "没有已清洗的行")
        out: dict[str, dict[str, float]] = {}
        for row in rows:
            b = out.setdefault(row["region"], {"qty": 0, "amount": 0.0})
            b["qty"] += row["qty"]; b["amount"] += row["amount"]
        state["summary"] = out
        return StepOutcome(bool(out), f"{len(out)} 个区域")

    def xlsx_write(state, args):
        from openpyxl import Workbook

        wb = Workbook(); ws = wb.active; ws.title = "明细"
        ws.append(["region", "city", "product_id", "qty", "price", "amount"])
        for r in state.get("rows") or []:
            ws.append([r["region"], r["city"], r["product_id"],
                       r["qty"], r["price"], r["amount"]])
        out = Path(state["workdir"]) / "report.xlsx"
        wb.save(out); state["report"] = str(out)
        return StepOutcome(out.exists(), str(out))

    def xlsx_verify(state, args):
        from openpyxl import load_workbook

        path = Path(state.get("report") or "")
        if not path.exists():
            return StepOutcome(False, "报表不存在")
        wb = load_workbook(path, read_only=True)
        names = list(wb.sheetnames); wb.close()
        state["verified"] = {"明细", "区域", "品类", "异常"} <= set(names)
        return StepOutcome(state["verified"], f"sheets={names}")

    # ---- 平台已有、但起点路线没用的能力 ----
    def load_products(state, args):
        state["products"] = _read(Path(state["workdir"]) / "products.csv")
        return StepOutcome(bool(state["products"]), f"{len(state['products'])} 个产品")

    def join_enrich(state, args):
        products = {p["product_id"]: p for p in state.get("products") or []}
        if not products:
            return StepOutcome(False, "没有产品表（缺读取产品表这一步）")
        rows, dropped = [], list(state.get("dropped") or [])
        for row in state.get("rows") or []:
            p = products.get(row["product_id"])
            if p is None:
                dropped.append({**row, "reason": "未知产品"})
                continue
            cost = float(p["cost"])
            rows.append({**row, "name": p["name"], "category": p["category"],
                         "cost": cost, "margin": row["amount"] - cost * row["qty"]})
        state["rows"] = rows
        state["dropped"] = dropped
        return StepOutcome(bool(rows), f"补全 {len(rows)} 行，异常 {len(dropped)}")

    def agg_category(state, args):
        rows = state.get("rows")
        # 工具不该抛异常：缺前置就返回失败，让后置条件与 trace 去记录它。
        # 抛 KeyError 会让"提案顺序提错了"看起来像框架崩了。
        if not rows:
            return StepOutcome(False, "没有可用行")
        if any("category" not in row for row in rows):
            return StepOutcome(False, "行里没有 category（缺 join 这一步）")
        out: dict[str, dict[str, float]] = {}
        for row in rows:
            b = out.setdefault(row["category"], {"qty": 0, "amount": 0.0, "margin": 0.0})
            b["qty"] += row["qty"]; b["amount"] += row["amount"]; b["margin"] += row["margin"]
        state["by_category"] = out
        return StepOutcome(bool(out), f"{len(out)} 个品类")

    def write_pro(state, args):
        """写四个 sheet：明细 / 区域 / 品类 / 异常。"""
        from openpyxl import Workbook
        from openpyxl.styles import Font

        rows = state.get("rows")
        if not rows or not state.get("summary") or not state.get("by_category"):
            return StepOutcome(False, "缺少 rows / summary / by_category")
        wb = Workbook()
        detail = wb.active; detail.title = "明细"
        detail.append(["order_id", "region", "city", "name", "category",
                       "qty", "price", "amount", "margin"])
        for c in detail[1]:
            c.font = Font(bold=True)
        for r in rows:
            detail.append([r["order_id"], r["region"], r["city"], r["name"],
                           r["category"], r["qty"], r["price"], r["amount"], r["margin"]])

        region = wb.create_sheet("区域")
        region.append(["region", "qty", "amount"])
        for k, v in sorted(state["summary"].items()):
            region.append([k, v["qty"], v["amount"]])

        cat = wb.create_sheet("品类")
        cat.append(["category", "qty", "amount", "margin"])
        for k, v in sorted(state["by_category"].items()):
            cat.append([k, v["qty"], v["amount"], v["margin"]])

        bad = wb.create_sheet("异常")
        bad.append(["order_id", "product_id", "reason"])
        for r in state.get("dropped") or []:
            bad.append([r.get("order_id"), r.get("product_id"), r.get("reason")])

        out = Path(state["workdir"]) / "report.xlsx"
        wb.save(out); state["report"] = str(out)
        return StepOutcome(out.exists(), str(out))

    for name, fn in [
        ("csv_load", csv_load), ("data_validate", data_validate),
        ("pivot", pivot), ("xlsx_write", xlsx_write), ("xlsx_verify", xlsx_verify),
        ("load_products", load_products), ("join_enrich", join_enrich),
        ("agg_category", agg_category), ("write_pro", write_pro),
    ]:
        box.register(name, fn)
    return box


def pro_toolbox() -> Toolbox:
    return register(Toolbox())
