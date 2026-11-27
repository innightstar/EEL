import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.runner import Runner  # noqa: E402
from eel.skillim import (  # noqa: E402
    aggregate,
    imitated_assets,
    make_csv,
    monolith_assets,
    monolith_toolbox,
    skill_toolbox,
    _clean_rows,
)


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"skill-{uuid.uuid4().hex[:6]}"
    d.mkdir()
    return d


class TestImitatedRoute(unittest.TestCase):
    def setUp(self):
        self.root = _workdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_route_mirrors_the_teachers_declared_steps(self):
        assets = imitated_assets()
        route = assets["route.skill-report"]
        self.assertEqual(route.children, [
            "flow.csv-load", "flow.data-validate", "flow.pivot",
            "flow.xlsx-write", "flow.xlsx-verify"])
        # 每步的 why 都必须指向教师技能，否则"模仿"没有出处
        for child in route.children:
            evidence = " ".join(assets[child].why.evidence)
            self.assertIn("@u_8ee34d77/xlsx-data-wizard-cn", evidence)

    def test_runs_and_reports_done(self):
        make_csv(self.root, "clean")
        task = {"id": "t", "task_class": "xlsx-report", "done": "verified is_true",
                "state": {"phase": "report", "workdir": str(self.root)}}
        res = Runner(imitated_assets(), skill_toolbox(),
                     run_dir=self.root / "trace").run(task)
        self.assertTrue(res.success)
        self.assertEqual(res.steps, 5)
        self.assertTrue((self.root / "report.xlsx").exists())

    def test_monolith_is_one_step(self):
        make_csv(self.root, "clean")
        task = {"id": "t", "task_class": "xlsx-report", "done": "verified is_true",
                "state": {"phase": "report", "workdir": str(self.root)}}
        res = Runner(monolith_assets(), monolith_toolbox(),
                     run_dir=self.root / "trace").run(task)
        self.assertTrue(res.success)
        self.assertEqual(res.steps, 1)

    def test_dropping_validation_changes_the_artifact(self):
        """摘掉校验这一步，脏数据会进报表——这是"可定位"的前提。"""
        make_csv(self.root, "dirty")
        assets = imitated_assets()
        route = assets["route.skill-report"]
        route.children = [c for c in route.children if c != "flow.data-validate"]
        task = {"id": "t", "task_class": "xlsx-report", "done": "verified is_true",
                "state": {"phase": "report", "workdir": str(self.root)}}
        Runner(assets, skill_toolbox(), run_dir=self.root / "trace").run(task)
        self.assertFalse((self.root / "report.xlsx").exists(),
                         "没有 rows 就不该写出报表")


class TestCleaningRule(unittest.TestCase):
    def test_rule_is_written_once(self):
        """任务规约里的清洗规则必须唯一——评价器用它独立重算。"""
        raw = [{"region": "e", "product": "a", "qty": "2", "price": "10"},
               {"region": "e", "product": "b", "qty": "", "price": "10"},
               {"region": "e", "product": "a", "qty": "9", "price": "99"}]
        rows = _clean_rows(raw)
        self.assertEqual(len(rows), 1)          # 空值丢、重复取首条
        self.assertEqual(rows[0]["amount"], 20)
        self.assertEqual(aggregate(rows)["e"]["qty"], 2)


if __name__ == "__main__":
    unittest.main()
