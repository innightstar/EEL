import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.spec import SpecError, SkillSpec, compile_spec, load_specs  # noqa: E402


def _spec(**kw):
    base = {
        "id": "demo", "teacher": "@x/demo", "source": "https://example.com/demo",
        "declared": "做两件事", "task_class": "demo",
        "steps": [
            {"id": "a", "tool": "csv_load", "claim": "先读", "writes": ["raw"],
             "reads": ["workdir"], "expects": ["raw exists"]},
            {"id": "b", "tool": "xlsx_write", "claim": "再写", "writes": ["report"],
             "reads": ["raw"], "expects": ["report exists"]},
        ],
    }
    base.update(kw)
    return SkillSpec.from_dict(base)


class TestSpecCompile(unittest.TestCase):
    def test_compiles_one_flow_per_declared_step(self):
        assets = compile_spec(_spec())
        self.assertEqual(len(assets.assets), 3)          # 2 流 + 1 路线
        route = assets[assets.roots[0]]
        self.assertEqual(len(route.children), 2)

    def test_each_flow_cites_the_teacher(self):
        assets = compile_spec(_spec())
        for child in assets[assets.roots[0]].children:
            evidence = " ".join(assets[child].why.evidence)
            self.assertIn("@x/demo", evidence)

    def test_route_acceptance_comes_from_the_last_step(self):
        assets = compile_spec(_spec())
        route = assets[assets.roots[0]]
        self.assertEqual(route.expects, ["report exists"])

    def test_missing_field_is_rejected(self):
        with self.assertRaises(SpecError):
            SkillSpec.from_dict({"id": "x"})

    def test_duplicate_step_id_rejected(self):
        with self.assertRaises(SpecError):
            _spec(steps=[
                {"id": "a", "tool": "t", "claim": "c", "writes": []},
                {"id": "a", "tool": "t", "claim": "c", "writes": []},
            ])

    def test_step_without_writes_rejected(self):
        with self.assertRaises(SpecError):
            _spec(steps=[{"id": "a", "tool": "t", "claim": "c"}])


class TestIsolation(unittest.TestCase):
    """隔离是这次实验的前提，必须被测试钉住。"""

    def test_framework_has_no_domain_knowledge(self):
        forbidden = ["import openpyxl", "from skills", "import skills",
                     "csv_load", "xlsx_write", "chart_write"]
        leaked = []
        for path in (ROOT / "eel").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                if needle in text:
                    leaked.append(f"{path.name}: {needle}")
        self.assertEqual(leaked, [], f"框架里出现了域知识：{leaked}")

    def test_checks_do_not_import_the_implementation(self):
        """评价器不能复用被评对象的代码——否则两边一起错，评价就成了自评。"""
        text = (ROOT / "checks" / "xlsx_checks.py").read_text(encoding="utf-8")
        self.assertNotIn("from skills", text)
        self.assertNotIn("import skills", text)
        self.assertNotIn("clean_rows", text)

    def test_shipped_specs_compile(self):
        specs = load_specs(ROOT / "specs" / "skills")
        self.assertGreaterEqual(len(specs), 2)
        for spec in specs:
            assets = compile_spec(spec)
            self.assertEqual(len(assets.roots), 1)
            self.assertEqual(len(assets[assets.roots[0]].children), len(spec.steps))


if __name__ == "__main__":
    unittest.main()
