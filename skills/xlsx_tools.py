"""技能实现层：**不在 `eel/` 里**。

这里放"某个技能具体怎么做"。框架不知道 xlsx 存在；教师声明只说要分几步；
真正的读写在这里。

换一个外来技能 = 加一个 `specs/skills/*.json` + 在 `register()` 里加一个工具。
框架代码一行都不用改——这是隔离的检验标准。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from eel.tools import StepOutcome, Toolbox


def clean_rows(raw: list[dict[str, str]]) -> list[dict[str, Any]]:
    """清洗规则（技能自己的实现）。

    **评价器不许 import 这个函数。** 两边共用同一份实现的话，规则写错了两边
    会一起错，评价就失去了独立性——那是自评，不是评价。
    """
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in raw:
        try:
            qty = int(row.get("qty", ""))
            price = float(row.get("price", ""))
        except (TypeError, ValueError):
            continue
        key = (row.get("region", ""), row.get("product", ""))
        if key in seen:
            continue
        seen.add(key)
        out.append({"region": key[0], "product": key[1], "qty": qty,
                    "price": price, "amount": qty * price})
    return out


def summarize(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        bucket = out.setdefault(row["region"], {"qty": 0, "amount": 0.0})
        bucket["qty"] += row["qty"]
        bucket["amount"] += row["amount"]
    return out


def _read_csv(workdir: Path) -> list[dict[str, str]]:
    with (workdir / "sales.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def register(box: Toolbox) -> Toolbox:
    def csv_load(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        state["raw"] = _read_csv(Path(state["workdir"]))
        return StepOutcome(True, f"{len(state['raw'])} 行")

    def data_validate(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        rows = clean_rows(state.get("raw") or [])
        state["rows"] = rows
        state["valid"] = len(rows) > 0
        return StepOutcome(bool(rows), f"有效 {len(rows)} 行")

    def pivot(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        # 严格：没有清洗过的行就直接失败，**不自己补洗**。
        #
        # 原来这里会顺手 clean 一遍，结果是删掉 `data_validate` 那一步也看不出
        # 质量损失——工具在替步骤兜底，于是"每步都有职责"这句话就是假的，
        # 可消融性也无从谈起。职责必须由步骤拥有。
        rows = state.get("rows")
        if rows is None:
            return StepOutcome(False, "没有已清洗的行（缺数据校验步）")
        state["summary"] = summarize(rows)
        return StepOutcome(bool(state["summary"]), f"{len(state['summary'])} 个区域")

    def xlsx_write(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import Workbook

        wb = Workbook()
        detail = wb.active
        detail.title = "明细"
        detail.append(["region", "product", "qty", "price", "amount"])
        for row in state.get("rows") or []:
            detail.append([row["region"], row["product"], row["qty"],
                           row["price"], row["amount"]])
        summary = wb.create_sheet("汇总")
        summary.append(["region", "qty", "amount"])
        for region, bucket in sorted((state.get("summary") or {}).items()):
            summary.append([region, bucket["qty"], bucket["amount"]])
        out = Path(state["workdir"]) / "report.xlsx"
        wb.save(out)
        state["report"] = str(out)
        return StepOutcome(out.exists(), str(out))

    def xlsx_verify(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import load_workbook

        path = Path(state.get("report") or "")
        if not path.exists():
            return StepOutcome(False, "报表不存在")
        wb = load_workbook(path, read_only=True)
        ok = {"明细", "汇总"} <= set(wb.sheetnames)
        names = list(wb.sheetnames)
        wb.close()
        state["verified"] = ok
        return StepOutcome(ok, f"sheets={names}")

    def chart_write(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import Workbook
        from openpyxl.chart import BarChart, Reference

        wb = Workbook()
        detail = wb.active
        detail.title = "明细"
        detail.append(["region", "product", "qty", "price", "amount"])
        for row in state.get("rows") or []:
            detail.append([row["region"], row["product"], row["qty"],
                           row["price"], row["amount"]])
        summary = wb.create_sheet("汇总")
        summary.append(["region", "qty", "amount"])
        for region, bucket in sorted((state.get("summary") or {}).items()):
            summary.append([region, bucket["qty"], bucket["amount"]])
        if summary.max_row > 1:
            chart = BarChart()
            chart.title = "按区域数量"
            data = Reference(summary, min_col=2, min_row=1, max_row=summary.max_row)
            cats = Reference(summary, min_col=1, min_row=2, max_row=summary.max_row)
            chart.add_data(data, titles_from_data=True)
            chart.set_categories(cats)
            summary.add_chart(chart, "E2")
        out = Path(state["workdir"]) / "report.xlsx"
        wb.save(out)
        state["report"] = str(out)
        return StepOutcome(out.exists(), str(out))

    def chart_verify(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import load_workbook

        path = Path(state.get("report") or "")
        if not path.exists():
            return StepOutcome(False, "报表不存在")
        wb = load_workbook(path)
        charts = len(getattr(wb["汇总"], "_charts", []))
        wb.close()
        state["chart_ready"] = charts > 0
        return StepOutcome(charts > 0, f"charts={charts}")

    box.register("csv_load", csv_load)
    box.register("data_validate", data_validate)
    box.register("pivot", pivot)
    box.register("xlsx_write", xlsx_write)
    box.register("xlsx_verify", xlsx_verify)
    box.register("chart_write", chart_write)
    box.register("chart_verify", chart_verify)
    return box


def skill_toolbox() -> Toolbox:
    return register(Toolbox())

SIMPLE = {
    "clean": [["east", "a", "2", "10"], ["east", "b", "1", "30"],
              ["west", "a", "5", "10"]],
    "messy": [["east", "a", "2", "10"], ["east", "b", "", "30"],
              ["west", "a", "x", "10"], ["west", "b", "4", "5"]],
}


def make_simple(root, dataset: str):
    """简易报表/图表任务的输入（region,product,qty,price）。"""
    import csv
    import shutil

    root = Path(root)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    with (root / "sales.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["region", "product", "qty", "price"])
        w.writerows(SIMPLE[dataset])
    return root
