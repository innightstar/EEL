import copy
import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.intake import (  # noqa: E402
    ACCEPT,
    HUMAN,
    MODEL,
    REJECT,
    Proposal,
    adjudicate,
    record,
    validate_proposal,
)
from eel.model import Asset, AssetKind, AssetSet  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from skills.xlsx_tools import skill_toolbox  # noqa: E402

SPEC = next(s for s in load_specs(ROOT / "specs" / "skills")
            if s.id == "xlsx-report")
BOX = skill_toolbox()


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"intake-{uuid.uuid4().hex[:6]}"
    d.mkdir()
    return d


def _assets() -> AssetSet:
    return compile_spec(SPEC)


def _task(root: Path, dataset: str = "clean") -> dict:
    import csv

    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    rows = {
        "clean": [["east", "a", "2", "10"], ["west", "b", "1", "20"]],
        "dirty": [["east", "a", "2", "10"], ["west", "b", "", "20"]],
    }[dataset]
    with (root / "sales.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["region", "product", "qty", "price"])
        w.writerows(rows)
    return {"id": f"t-{dataset}", "task_class": SPEC.task_class,
            "done": SPEC.done,
            "state": {"phase": SPEC.task_class, "workdir": str(root)}}


def _run(assets, task, seed):
    return Runner(assets, BOX, run_dir=Path(task["state"]["workdir"]) / "trace").run(
        task, seed=seed)


def _verify(task):
    from checks.xlsx_checks import check_report

    return check_report(Path(task["state"]["workdir"]))


def _prepare(task):
    return _task(Path(task["state"]["workdir"]), task["id"].split("-")[-1])


class TestProposalShape(unittest.TestCase):
    def test_author_must_be_known(self):
        with self.assertRaises(ValueError):
            Proposal(id="p", author="外星人", kind="add_flow",
                     rationale="x", assets=_assets())

    def test_rationale_is_required(self):
        with self.assertRaises(ValueError):
            Proposal(id="p", author=MODEL, kind="add_flow",
                     rationale="   ", assets=_assets())


class TestValidation(unittest.TestCase):
    def test_no_change_is_rejected(self):
        incumbent = _assets()
        proposal = Proposal(id="p", author=MODEL, kind="add_flow",
                            rationale="什么都不改", assets=copy.deepcopy(incumbent))
        self.assertIn("没有任何改动", " ".join(validate_proposal(incumbent, proposal)))

    def test_new_flow_without_claim_is_rejected(self):
        incumbent = _assets()
        proposed = copy.deepcopy(incumbent)
        route = proposed[proposed.roots[0]]
        ghost = Asset(id="flow.ghost", kind=AssetKind.FLOW, why=None,
                      action=None, writes=["x"])
        proposed.assets["flow.ghost"] = ghost
        route.children = list(route.children) + ["flow.ghost"]
        proposal = Proposal(id="p", author=MODEL, kind="add_flow",
                            rationale="加一步", assets=proposed)
        problems = validate_proposal(incumbent, proposal)
        self.assertTrue(any("why.claim" in p for p in problems), problems)

    def test_dangling_child_is_rejected(self):
        incumbent = _assets()
        proposed = copy.deepcopy(incumbent)
        proposed[proposed.roots[0]].children = list(
            proposed[proposed.roots[0]].children) + ["flow.nope"]
        proposal = Proposal(id="p", author=HUMAN, kind="add_flow",
                            rationale="加一步", assets=proposed)
        self.assertTrue(any("不存在" in p for p in validate_proposal(incumbent, proposal)))

    def test_deleting_a_referenced_asset_is_rejected(self):
        incumbent = _assets()
        proposed = copy.deepcopy(incumbent)
        route = proposed[proposed.roots[0]]
        victim = route.children[0]
        del proposed.assets[victim]          # 子流没了但路线还引用着
        proposal = Proposal(id="p", author=HUMAN, kind="drop_flow",
                            rationale="删掉", assets=proposed)
        self.assertTrue(any("引用" in p for p in validate_proposal(incumbent, proposal)))


class TestAdjudication(unittest.TestCase):
    def setUp(self):
        self.root = _workdir()
        self.tasks = [_task(self.root / "a", "clean")]

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _propose_inserting_a_step(self) -> Proposal:
        """人工/模型提的"加法变异"：把校验步骤插回来。"""
        incumbent = _assets()
        proposed = copy.deepcopy(incumbent)
        route = proposed[proposed.roots[0]]
        if "flow.demo.check" not in proposed.assets:
            proposed.assets["flow.demo.check"] = Asset(
                id="flow.demo.check", kind=AssetKind.FLOW,
                why=copy.deepcopy(proposed[route.children[0]].why),
                action=None, writes=["extra"], expects=["extra exists"],
            )
        route.children = list(route.children) + ["flow.demo.check"]
        return Proposal(id="add-check", author=HUMAN, kind="add_flow",
                        rationale="补一步额外的可观测检查", assets=proposed)

    def test_same_artifact_higher_cost_is_rejected(self):
        incumbent = _assets()
        proposal = self._propose_inserting_a_step()
        outcome = adjudicate(incumbent, proposal, self.tasks, _run, _verify, _prepare)
        self.assertEqual(outcome.verdict, REJECT)
        self.assertIn("都不优于", " ".join(outcome.reasons))

    def test_quality_loss_is_rejected_even_if_cheaper(self):
        incumbent = _assets()
        broken = copy.deepcopy(incumbent)
        route = broken[broken.roots[0]]
        route.children = [c for c in route.children if "data_validate" not in c]
        proposal = Proposal(id="drop-validate", author=MODEL, kind="drop_flow",
                            rationale="少一步应该更省", assets=broken)
        tasks = [_task(self.root / "dirty", "dirty")]
        outcome = adjudicate(incumbent, proposal, tasks, _run, _verify, _prepare)
        self.assertEqual(outcome.verdict, REJECT)
        self.assertTrue(any("质量下降" in r for r in outcome.reasons), outcome.reasons)

    def test_provenance_is_recorded(self):
        incumbent = _assets()
        proposal = self._propose_inserting_a_step()
        outcome = adjudicate(incumbent, proposal, self.tasks, _run, _verify, _prepare)
        path = record(outcome, self.root / "ledger.jsonl")
        row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["author"], HUMAN)
        self.assertEqual(row["kind"], "add_flow")
        self.assertIn("verdict", row)


if __name__ == "__main__":
    unittest.main()
