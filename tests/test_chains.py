import sys
import tempfile
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from skills.chains import clean_csv, pandas_report, sql_report, stdlib_aggregate  # noqa: E402

CLEAN = """region,product,qty,price
east,a,2,10
east,b,1,30
west,a,5,10
"""

MESSY = """region,product,qty,price
east,a,2,10
east,b,,30
west,a,x,10
west,b,4,5
east,a,9,9
"""


class TestClean(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = {"workdir": str(self.tmp)}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, text):
        (self.tmp / "sales.csv").write_text(text, encoding="utf-8")

    def test_dirty_rows_are_dropped_and_counted(self):
        self._write(MESSY)
        out = clean_csv(self.state, {})
        self.assertTrue(out.ok)
        # 1 行空 qty + 1 行 qty='x' + 1 行重复键
        self.assertEqual(self.state["dropped"], 3)
        self.assertEqual(out.note, "保留 2 行，丢弃 3 行")

    def test_clean_data_drops_nothing(self):
        self._write(CLEAN)
        clean_csv(self.state, {})
        self.assertEqual(self.state["dropped"], 0)

    def test_missing_column_is_reported(self):
        (self.tmp / "sales.csv").write_text("region,qty\nx,1\n", encoding="utf-8")
        out = clean_csv(self.state, {})
        self.assertFalse(out.ok)
        self.assertIn("缺列", out.note)

    def test_duplicate_keeps_first(self):
        self._write(MESSY)
        clean_csv(self.state, {})
        body = (self.tmp / "sales.clean.csv").read_text(encoding="utf-8")
        self.assertIn("west,b,4,5", body)
        self.assertNotIn("east,a,9,9", body, "重复键应保留首条")


class TestChainsAreStrict(unittest.TestCase):
    """G1：三条链都不得静默兜底——没有清洗就必须失败。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = {"workdir": str(self.tmp)}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_chains_fail_without_clean_step(self):
        (self.tmp / "sales.csv").write_text(MESSY, encoding="utf-8")
        for fn in (pandas_report, stdlib_aggregate, sql_report):
            out = fn(self.state, {})
            self.assertFalse(out.ok, f"{fn.__name__} 不该在缺清洗时成功")

    def test_all_chains_agree_after_clean(self):
        (self.tmp / "sales.csv").write_text(MESSY, encoding="utf-8")
        results = {}
        for fn in (stdlib_aggregate, sql_report):
            state = {"workdir": str(self.tmp)}
            clean_csv(state, {})
            out = fn(state, {})
            self.assertTrue(out.ok, out.note)
            results[fn.__name__] = (
                [tuple(sorted(r.items())) for r in state["rows"]],
                {k: (v["qty"], round(v["amount"], 6))
                 for k, v in state["summary"].items()},
            )
        self.assertEqual(results["stdlib_aggregate"], results["sql_report"],
                         "stdlib 与 SQL 必须给出同样的明细与汇总")


if __name__ == "__main__":
    unittest.main()
