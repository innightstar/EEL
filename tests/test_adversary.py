import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.adversary import (  # noqa: E402
    MISENTRY,
    apply_suggestions,
    counterexamples,
    distinguishing_features,
    heldout_from,
    summary,
)
from eel.model import AssetSet  # noqa: E402
from eel.runner import ExploreAgent, Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASKS = [
    {"id": "t-dep", "task_class": "dep-repair",
     "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}},
    {"id": "t-conflict", "task_class": "conflict-repair",
     "state": {"repo": "demo", "build": "broken", "cause": "dep_conflict"}},
]


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"adv-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


class TestDistinguishingFeatures(unittest.TestCase):
    def test_finds_value_never_seen_in_good_samples(self):
        good = [{"cause": "missing_dep", "build": "broken"}]
        bad = {"cause": "dep_conflict", "build": "broken"}
        self.assertEqual(distinguishing_features(bad, good), {"cause": "dep_conflict"})

    def test_shared_values_are_not_distinguishing(self):
        good = [{"cause": "missing_dep", "build": "broken"}]
        bad = {"cause": "missing_dep", "build": "broken"}
        self.assertEqual(distinguishing_features(bad, good), {})

    def test_no_good_samples_means_no_claims(self):
        self.assertEqual(distinguishing_features({"a": 1}, []), {})

    def test_composite_values_are_skipped(self):
        good = [{"cfg": {"x": 1}}]
        bad = {"cfg": {"x": 2}}
        self.assertEqual(distinguishing_features(bad, good), {})


class TestCounterexamples(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.assets = AssetSet.load(NODES)
        self.runner = Runner(
            self.assets, demo_toolbox(), agent=ExploreAgent(waste_prob=0.0),
            run_dir=self.workdir, model_version="fake-1", asset_set_commit="test",
        )
        self.samples = [(t, self.runner.run(t, seed=0)) for t in TASKS]

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_misentry_becomes_a_boundary_suggestion(self):
        # route.fix-generic 在 dep_conflict 上误进
        exs = counterexamples(self.assets, "route.fix-generic", self.samples)
        self.assertEqual(len(exs), 1)
        self.assertEqual(exs[0].kind, MISENTRY)
        self.assertEqual(exs[0].task_id, "t-conflict")
        self.assertIn("cause == dep_conflict", exs[0].suggested_invalid_when)

    def test_clean_route_has_no_counterexamples(self):
        exs = counterexamples(self.assets, "route.repair-missing-dep", self.samples)
        self.assertEqual(exs, [])

    def test_heldout_keeps_the_failing_task(self):
        exs = counterexamples(self.assets, "route.fix-generic", self.samples)
        tasks = {t["id"]: t for t in TASKS}
        held = heldout_from(exs, tasks)
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]["expectation"], "reject_or_deviate")

    def test_apply_suggestions_returns_patched_copy(self):
        exs = counterexamples(self.assets, "route.fix-generic", self.samples)
        patched = apply_suggestions(self.assets, exs)
        self.assertIn("cause == dep_conflict", patched["route.fix-generic"].invalid_when)
        self.assertEqual(self.assets["route.fix-generic"].invalid_when, [])

    def test_patched_route_no_longer_mis_enters(self):
        """补上边界后，同一个任务不该再走这条路线。"""
        exs = counterexamples(self.assets, "route.fix-generic", self.samples)
        patched = apply_suggestions(self.assets, exs)
        runner = Runner(
            patched, demo_toolbox(), agent=ExploreAgent(waste_prob=0.0),
            run_dir=self.workdir / "patched", model_version="fake-1",
            asset_set_commit="test",
        )
        res = runner.run(TASKS[1], seed=0)
        self.assertNotEqual(res.route, "route.fix-generic")

    def test_summary_reports_suggestion_count(self):
        exs = counterexamples(self.assets, "route.fix-generic", self.samples)
        self.assertIn("候选谓词", summary(exs))
        self.assertIn("无反例", summary([]))


if __name__ == "__main__":
    unittest.main()
