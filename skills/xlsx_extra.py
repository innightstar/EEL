"""第三个技能类用到的两个工具：排行与三页输出。

它们不属于已有的报表/图表技能，因此是**真的新增能力**——
第三个类要付的正是这两条流的训练成本。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from eel.tools import StepOutcome, Toolbox


def topn(rows: list[dict[str, Any]], n: int = 2) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: -r["amount"])[:n]


def register(box: Toolbox) -> Toolbox:
    def rank_top(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        rows = state.get("rows")
        if not rows:
            return StepOutcome(False, "没有可用行")
        state["top"] = topn(rows, int(args.get("n", 2)))
        return StepOutcome(bool(state["top"]), f"前 {len(state['top'])} 条")

    def rank_write(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import Workbook

        rows = state.get("rows")
        top = state.get("top")
        summary = state.get("summary")
        if not rows or not top or not summary:
            return StepOutcome(False, "缺少 rows / top / summary")
        wb = Workbook()
        detail = wb.active
        detail.title = "明细"
        detail.append(["region", "product", "qty", "price", "amount"])
        for r in rows:
            detail.append([r["region"], r["product"], r["qty"], r["price"], r["amount"]])
        agg = wb.create_sheet("汇总")
        agg.append(["region", "qty", "amount"])
        for k, v in sorted(summary.items()):
            agg.append([k, v["qty"], v["amount"]])
        board = wb.create_sheet("排行")
        board.append(["region", "product", "amount"])
        for r in top:
            board.append([r["region"], r["product"], r["amount"]])
        out = Path(state["workdir"]) / "report.xlsx"
        wb.save(out)
        state["report"] = str(out)
        return StepOutcome(out.exists(), str(out))

    box.register("rank_top", rank_top)
    box.register("rank_write", rank_write)
    return box
