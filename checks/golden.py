"""对照冻结基准：把 EEL 的产物和**原始定义算出的产物**逐格比。

和"重算期望值再比"的区别：基准是文件，只读不写。EEL 的实现怎么改都不会
影响基准——所以规则漂移会当场露出来，而不是两边一起漂。

对比粒度到**单元格**，并且报出第一个不一致的位置。只说"不通过"没有诊断价值。
"""

from __future__ import annotations

import json
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent.parent / "fixtures" / "golden"


def load(family: str, dataset: str) -> dict | None:
    path = GOLDEN / f"{family}-{dataset}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _norm(value):
    """数值统一成 float 再比，避免 20 vs 20.0 这种假差异。"""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def compare_with(golden: dict, workdir: Path) -> tuple[bool, str]:
    """拿**内存里的基准**逐格比。规模实验里每个任务都有自己的基准。"""
    from openpyxl import load_workbook

    out = Path(workdir) / "report.xlsx"
    if not out.exists():
        return False, "report.xlsx 不存在"
    wb = load_workbook(out, read_only=True)
    try:
        for sheet, want_rows in golden["sheets"].items():
            if sheet not in wb.sheetnames:
                return False, f"缺 sheet {sheet}"
            got_rows = [list(r) for r in wb[sheet].iter_rows(values_only=True)]
            if len(got_rows) != len(want_rows):
                return False, f"{sheet} 行数 {len(got_rows)} != 基准 {len(want_rows)}"
            for r, (got, want) in enumerate(zip(got_rows, want_rows), start=1):
                if len(got) != len(want):
                    return False, f"{sheet} 第 {r} 行列数 {len(got)} != {len(want)}"
                for c, (g, w) in enumerate(zip(got, want), start=1):
                    if _norm(g) != _norm(w):
                        return False, (f"{sheet} 第 {r} 行第 {c} 列："
                                       f"实际 {g!r} ≠ 基准 {w!r}")
    finally:
        wb.close()
    return True, "逐格与基准一致"


def compare(workdir: Path, family: str, dataset: str) -> tuple[bool, str]:
    from openpyxl import load_workbook

    golden = load(family, dataset)
    if golden is None:
        return False, f"没有 {family}-{dataset} 的基准（先跑 scripts/build_golden.py）"
    out = workdir / "report.xlsx"
    if not out.exists():
        return False, "report.xlsx 不存在"

    wb = load_workbook(out, read_only=True)
    try:
        for sheet, want_rows in golden["sheets"].items():
            if sheet not in wb.sheetnames:
                return False, f"缺 sheet {sheet}"
            got_rows = [list(r) for r in wb[sheet].iter_rows(values_only=True)]
            if len(got_rows) != len(want_rows):
                return False, f"{sheet} 行数 {len(got_rows)} != 基准 {len(want_rows)}"
            for r, (got, want) in enumerate(zip(got_rows, want_rows), start=1):
                if len(got) != len(want):
                    return False, f"{sheet} 第 {r} 行列数 {len(got)} != {len(want)}"
                for c, (g, w) in enumerate(zip(got, want), start=1):
                    if _norm(g) != _norm(w):
                        return False, (f"{sheet} 第 {r} 行第 {c} 列："
                                       f"实际 {g!r} ≠ 基准 {w!r}")
    finally:
        wb.close()
    return True, "逐格与基准一致"


def list_golden() -> list[Path]:
    return sorted(GOLDEN.glob("*.json")) if GOLDEN.exists() else []
