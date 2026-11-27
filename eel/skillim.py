"""技能模仿域：以外部 skill 的**声明**为教师，拆成 EEL 的流。

外部没有"Agent"这个复合物可对照（EEL 的定义是首创：流 + skill + script + 泛用知识），
所以对照只能放在 **skill 层**：

- **教师**：`@u_8ee34d77/xlsx-data-wizard-cn`（SkillHub 真实条目，我们抓到的语料）
  它声明的能力是「数据读取、数据校验、数据透视表、报表生成、文件分析」。
- **学生**：把这五件事拆成五条流，每条带 P/Q，真跑 openpyxl 产出 xlsx。
- **基线**：把同样的事塞进**一个**工具里（模拟 skill 的一次整体调用）。

于是对照的问题变成：**同样一个技能，拆成流之后多了什么？**
多出来的不是成功率（两者都能做对），而是**可定位性**：失败时能指出是哪一步，
以及**可消融性**：每一步都能被单独拿掉测贡献。

任务规约（验收由评价器**独立重算**，不读学生的自述）：

| 项 | 要求 |
|---|---|
| 输入 | `sales.csv`：region,product,qty,price |
| 清洗规则 | 丢弃 qty 或 price 为空/非数字的行；按 (region,product) 去重取首条 |
| 产出 | `report.xlsx`，两个 sheet：「明细」全部有效行；「汇总」每 region 的 qty 合计与金额合计 |
"""

from __future__ import annotations

import csv
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model import Action, Asset, AssetKind, AssetSet, Precondition, Rationale
from .tools import StepOutcome, Toolbox

# 教师技能的来源（可核查）
TEACHER = "@u_8ee34d77/xlsx-data-wizard-cn"
TEACHER_URL = "https://api.skillhub.cn/u_8ee34d77/xlsx-data-wizard-cn"

DATASETS: dict[str, list[list[str]]] = {
    "clean": [
        ["east", "a", "2", "10"],
        ["east", "b", "1", "30"],
        ["west", "a", "5", "10"],
    ],
    "dirty": [
        ["east", "a", "2", "10"],
        ["east", "b", "", "30"],      # qty 空 → 丢
        ["west", "a", "x", "10"],     # qty 非数字 → 丢
        ["west", "b", "4", "5"],
    ],
    "dup": [
        ["east", "a", "2", "10"],
        ["east", "a", "9", "99"],     # 重复 → 取首条
        ["west", "b", "1", "20"],
    ],
}


def make_csv(root: Path, name: str) -> Path:
    """铺一个真 CSV。"""
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    path = root / "sales.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["region", "product", "qty", "price"])
        w.writerows(DATASETS[name])
    return path


# --------------------------------------------------------------------------
# 学生：五条流，每步只做一件事
# --------------------------------------------------------------------------


def _clean_rows(raw: list[dict[str, str]]) -> list[dict[str, Any]]:
    """清洗规则——任务规约的一部分，独立检查里也用同一份规则。"""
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


def aggregate(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    summary: dict[str, dict[str, float]] = {}
    for row in rows:
        bucket = summary.setdefault(row["region"], {"qty": 0, "amount": 0.0})
        bucket["qty"] += row["qty"]
        bucket["amount"] += row["amount"]
    return summary


def skill_toolbox() -> Toolbox:
    box = Toolbox()

    def load(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        path = Path(state["workdir"]) / "sales.csv"
        with path.open(encoding="utf-8", newline="") as fh:
            state["raw"] = list(csv.DictReader(fh))
        return StepOutcome(True, f"{len(state['raw'])} 行")

    def validate(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        rows = _clean_rows(state.get("raw") or [])
        state["rows"] = rows
        state["valid"] = len(rows) > 0
        return StepOutcome(bool(rows), f"有效 {len(rows)} 行")

    def pivot(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        state["summary"] = aggregate(state.get("rows") or [])
        return StepOutcome(bool(state["summary"]), f"{len(state['summary'])} 个区域")

    def write(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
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

    def verify(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import load_workbook

        path = Path(state.get("report") or "")
        if not path.exists():
            return StepOutcome(False, "报表不存在")
        wb = load_workbook(path, read_only=True)
        ok = {"明细", "汇总"} <= set(wb.sheetnames)
        names = list(wb.sheetnames)
        wb.close()          # 不关会在 Windows 上锁住文件，下一次重铺目录就失败
        state["verified"] = ok
        return StepOutcome(ok, f"sheets={names}")

    box.register("csv_load", load)
    box.register("data_validate", validate)
    box.register("pivot", pivot)
    box.register("xlsx_write", write)
    box.register("xlsx_verify", verify)
    return box


def monolith_toolbox() -> Toolbox:
    """基线：把五件事塞进一次"技能调用"里，中间过程不可观测。"""
    box = Toolbox()

    def make_report(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        from openpyxl import Workbook

        path = Path(state["workdir"]) / "sales.csv"
        with path.open(encoding="utf-8", newline="") as fh:
            rows = _clean_rows(list(csv.DictReader(fh)))
        wb = Workbook()
        detail = wb.active
        detail.title = "明细"
        detail.append(["region", "product", "qty", "price", "amount"])
        for row in rows:
            detail.append([row["region"], row["product"], row["qty"],
                           row["price"], row["amount"]])
        summary = wb.create_sheet("汇总")
        summary.append(["region", "qty", "amount"])
        for region, bucket in sorted(aggregate(rows).items()):
            summary.append([region, bucket["qty"], bucket["amount"]])
        out = Path(state["workdir"]) / "report.xlsx"
        wb.save(out)
        state.update(rows=rows, summary=aggregate(rows), report=str(out),
                     valid=True, verified=out.exists())
        return StepOutcome(out.exists(), str(out))

    box.register("make_report", make_report)
    return box


# --------------------------------------------------------------------------
# 资产：五条流 vs 一条整体
# --------------------------------------------------------------------------


def _why(claim: str, source: str) -> Rationale:
    return Rationale(claim=claim, evidence=[f"skill:{TEACHER}", f"step:{source}"])


def imitated_assets() -> AssetSet:
    """从教师的声明拆出五条流。每条 why 都指向教师技能的对应声明。"""
    a: dict[str, Asset] = {}

    a["flow.csv-load"] = Asset(
        id="flow.csv-load", kind=AssetKind.FLOW,
        why=_why("报表的第一步必须把源数据读进来，否则后续只有空状态", "数据读取"),
        action=Action("csv_load"), reads=["workdir"], writes=["raw"],
        expects=["raw exists"],
        notes=f"教师声明包含「数据读取」；来源 {TEACHER}",
    )
    a["flow.data-validate"] = Asset(
        id="flow.data-validate", kind=AssetKind.FLOW,
        why=_why("脏数据必须在汇总前清理，否则错值会一路进报表", "数据校验"),
        action=Action("data_validate"), reads=["raw"], writes=["rows", "valid"],
        expects=["valid is_true"],
        notes=f"教师声明包含「数据校验」；来源 {TEACHER}",
    )
    a["flow.pivot"] = Asset(
        id="flow.pivot", kind=AssetKind.FLOW,
        why=_why("汇总表是按区域聚合，必须先算出聚合值再写文件", "数据透视表"),
        action=Action("pivot"), reads=["rows"], writes=["summary"],
        expects=["summary exists"],
        notes=f"教师声明包含「数据透视表」；来源 {TEACHER}",
    )
    a["flow.xlsx-write"] = Asset(
        id="flow.xlsx-write", kind=AssetKind.FLOW,
        why=_why("报表是最终交付物，两个 sheet 缺一不可", "报表生成"),
        action=Action("xlsx_write"), reads=["workdir", "rows", "summary"],
        writes=["report"], expects=["report exists"],
        notes=f"教师声明包含「报表生成」；来源 {TEACHER}",
    )
    a["flow.xlsx-verify"] = Asset(
        id="flow.xlsx-verify", kind=AssetKind.FLOW,
        why=_why("写文件成功不等于文件可用，必须重新打开读一次", "文件分析"),
        action=Action("xlsx_verify"), reads=["report"], writes=["verified"],
        expects=["verified is_true"],
        notes=f"教师声明包含「文件分析」；来源 {TEACHER}",
    )
    a["route.skill-report"] = Asset(
        id="route.skill-report", kind=AssetKind.ROUTE,
        why=_why("把技能的五步声明拆成流，使每一步都可校验、可消融", "整体"),
        entry=Precondition(all_of=["phase == report"]),
        children=["flow.csv-load", "flow.data-validate", "flow.pivot",
                  "flow.xlsx-write", "flow.xlsx-verify"],
        expects=["verified is_true"],
    )
    return AssetSet(assets=a, roots=["route.skill-report"])


def monolith_assets() -> AssetSet:
    """基线资产：一条流干完五件事。"""
    a = {
        "flow.make-report": Asset(
            id="flow.make-report", kind=AssetKind.FLOW,
            why=_why("技能被整体调用一次，产出报表", "整体调用"),
            action=Action("make_report"), reads=["workdir"], writes=["verified"],
            expects=["verified is_true"],
        ),
        "route.monolith": Asset(
            id="route.monolith", kind=AssetKind.ROUTE,
            why=_why("整体调用：一次动作干完五件事", "整体调用"),
            entry=Precondition(all_of=["phase == report"]),
            children=["flow.make-report"], expects=["verified is_true"],
        ),
    }
    return AssetSet(assets=a, roots=["route.monolith"])


@dataclass
class SkillTask:
    id: str
    dataset: str
    root: Path

    def to_dict(self) -> dict[str, Any]:
        self.root = make_csv(self.root, self.dataset).parent
        return {"id": self.id, "task_class": "xlsx-report",
                # 完成判据由任务声明——核心里写死的是玩具域的 tests == pass
                "done": "verified is_true",
                "state": {"phase": "report", "workdir": str(self.root)}}
