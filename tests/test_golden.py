import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checks.golden import compare, list_golden, load  # noqa: E402


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"golden-{uuid.uuid4().hex[:6]}"
    d.mkdir()
    return d


def _write(path: Path, sheets: dict[str, list[list]]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    wb.save(path)


class TestGolden(unittest.TestCase):
    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_golden_files_exist(self):
        names = {p.name for p in list_golden()}
        self.assertIn("report-clean.json", names)
        self.assertIn("report-messy.json", names)

    def test_exact_match_passes(self):
        golden = load("report", "clean")
        _write(self.root / "report.xlsx", golden["sheets"])
        ok, why = compare(self.root, "report", "clean")
        self.assertTrue(ok, why)
        self.assertIn("基准一致", why)

    def test_one_cell_off_is_caught_with_position(self):
        """基准要能指出**哪个格**不对——只说"不通过"没有诊断价值。"""
        golden = load("report", "clean")
        sheets = {k: [list(r) for r in v] for k, v in golden["sheets"].items()}
        sheets["明细"][1][1] = "wrong"
        _write(self.root / "report.xlsx", sheets)
        ok, why = compare(self.root, "report", "clean")
        self.assertFalse(ok)
        self.assertIn("第 2 行第 2 列", why)
        self.assertIn("wrong", why)

    def test_missing_sheet_is_caught(self):
        golden = load("report", "clean")
        sheets = {"明细": golden["sheets"]["明细"]}
        _write(self.root / "report.xlsx", sheets)
        ok, why = compare(self.root, "report", "clean")
        self.assertFalse(ok)
        self.assertIn("缺 sheet", why)

    def test_numeric_formatting_is_not_a_false_positive(self):
        """20 与 20.0 不该算不一致。"""
        golden = load("report", "clean")
        sheets = {k: [list(r) for r in v] for k, v in golden["sheets"].items()}
        rows = sheets["汇总"]
        sheets["汇总"] = [rows[0]] + [[r[0], float(r[1]), float(r[2])] for r in rows[1:]]
        _write(self.root / "report.xlsx", sheets)
        ok, why = compare(self.root, "report", "clean")
        self.assertTrue(ok, why)

    def test_missing_golden_is_reported(self):
        ok, why = compare(self.root, "report", "nope")
        self.assertFalse(ok)
        self.assertIn("基准", why)


if __name__ == "__main__":
    unittest.main()
