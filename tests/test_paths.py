import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.paths import (  # noqa: E402
    PathCandidate,
    PathStore,
    extract,
    select,
    wilson_lower,
)
from eel.model import AssetSet  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"
TASK = {"id": "t", "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"path-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


def _cand(steps, *, trials, wins, area=200, entry=None, task_class="fix"):
    return PathCandidate(
        id="x", task_class=task_class, steps=list(steps), entry=entry or [],
        trials=trials, wins=wins, total_area=area * trials, total_steps=len(steps) * trials,
    )


class TestWilson(unittest.TestCase):
    def test_no_trials_is_zero(self):
        self.assertEqual(wilson_lower(0, 0), 0.0)

    def test_lucky_single_trial_loses_to_solid_record(self):
        """这是整个设计的理由：1/1 不能压过 47/50。"""
        lucky = wilson_lower(1, 1)
        solid = wilson_lower(47, 50)
        self.assertLess(lucky, solid)

    def test_more_evidence_raises_lower_bound_at_same_rate(self):
        self.assertLess(wilson_lower(5, 10), wilson_lower(50, 100))

    def test_higher_rate_raises_lower_bound_at_same_evidence(self):
        self.assertLess(wilson_lower(20, 50), wilson_lower(40, 50))

    def test_bounded(self):
        for w, t in [(0, 5), (5, 5), (1, 100)]:
            self.assertGreaterEqual(wilson_lower(w, t), 0.0)
            self.assertLessEqual(wilson_lower(w, t), 1.0)


class TestExtract(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_extracts_real_path_from_trace(self):
        runner = Runner(AssetSet.load(NODES), demo_toolbox(), run_dir=self.workdir)
        res = runner.run(TASK)
        got = extract(res.trace_path, "dep-repair")
        self.assertIsNotNone(got)
        candidate, success = got
        self.assertTrue(success)
        self.assertEqual(candidate.steps, ["flow.install", "flow.rebuild", "flow.tests"])
        self.assertGreaterEqual(candidate.total_area, 0)
        # 入口条件来自第一条记录里成立的谓词
        self.assertIn("cause == missing_dep", candidate.entry)

    def test_single_step_is_not_a_path(self):
        runner = Runner(AssetSet.load(NODES), demo_toolbox(), run_dir=self.workdir,
                        model_version="t", asset_set_commit="t")
        res = runner.run({"id": "s", "state": {"build": "ok"}}, max_steps=1)
        # 该任务没人认领/一步结束，不应被收为路径
        got = extract(res.trace_path, "misc") if Path(res.trace_path).exists() else None
        if got is not None:
            self.assertGreaterEqual(len(got[0].steps), 2)


class TestStore(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.store = PathStore(self.workdir / "paths")

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_same_signature_merges(self):
        c = _cand(["a", "b"], trials=1, wins=1)
        self.store.record(c, success=True)
        self.store.record(c, success=True)
        self.store.record(c, success=False)
        rows = self.store.load()
        self.assertEqual(len(rows), 1, "同一条路走三次不该变成三个候选")
        self.assertEqual((rows[0].trials, rows[0].wins), (3, 2))

    def test_different_steps_are_different_paths(self):
        self.store.record(_cand(["a", "b"], trials=1, wins=1), True)
        self.store.record(_cand(["a", "c"], trials=1, wins=1), True)
        self.assertEqual(len(self.store.load()), 2)

    def test_different_task_class_is_different_path(self):
        self.store.record(_cand(["a", "b"], trials=1, wins=1, task_class="x"), True)
        self.store.record(_cand(["a", "b"], trials=1, wins=1, task_class="y"), True)
        self.assertEqual(len(self.store.load()), 2)

    def test_area_accumulates(self):
        c = _cand(["a", "b"], trials=1, wins=1, area=100)
        self.store.record(c, True)
        self.store.record(c, True)
        self.assertEqual(self.store.load()[0].mean_area, 100.0)


class TestSelect(unittest.TestCase):
    def test_picks_higher_lower_bound(self):
        solid = _cand(["good", "path"], trials=50, wins=47)
        mediocre = _cand(["meh", "path"], trials=50, wins=30)
        sel = select([solid, mediocre], {}, "fix")
        self.assertTrue(sel)
        self.assertEqual(sel.chosen.steps, ["good", "path"])
        self.assertIn("下界", sel.why)

    def test_thin_evidence_is_not_selected(self):
        lucky = _cand(["lucky"], trials=1, wins=1)
        sel = select([lucky], {}, "fix", min_trials=3)
        self.assertFalse(sel)
        self.assertIn("证据不足", sel.why)

    def test_cheaper_wins_on_tie(self):
        a = _cand(["a", "b"], trials=20, wins=10, area=100)
        b = _cand(["a", "c"], trials=20, wins=10, area=300)
        sel = select([a, b], {}, "fix")
        self.assertEqual(sel.chosen.steps, ["a", "b"])

    def test_entry_condition_filters(self):
        only_missing_dep = _cand(["x", "y"], trials=10, wins=10,
                                 entry=["cause == missing_dep"])
        sel = select([only_missing_dep], {"cause": "stale_cache"}, "fix")
        self.assertFalse(sel)
        self.assertIn("没有适用路径", sel.why)

    def test_lucky_beats_nothing_but_not_solid(self):
        lucky = _cand(["lucky"], trials=3, wins=3)
        solid = _cand(["solid", "long"], trials=50, wins=47)
        sel = select([lucky, solid], {}, "fix")
        self.assertEqual(sel.chosen.steps, ["solid", "long"])

    def test_near_equal_bounds_prefer_shorter_path(self):
        """下界只差 0.03（在 0.05 门槛内）时，胜负不该由浮点抖动决定；取更短的那条。"""
        long_path = _cand(["a", "b", "c", "d"], trials=60, wins=60 * 3 // 4)  # 0.645
        short_path = _cand(["a", "b"], trials=55, wins=41)                    # 0.617
        sel = select([long_path, short_path], {}, "fix")
        self.assertEqual(sel.chosen.steps, ["a", "b"])
        self.assertIn("并列", sel.why)

    def test_identical_evidence_prefers_shorter_path(self):
        long_path = _cand(["a", "b", "c", "d"], trials=40, wins=30)
        short_path = _cand(["a", "b"], trials=40, wins=30)
        sel = select([long_path, short_path], {}, "fix")
        self.assertEqual(sel.chosen.steps, ["a", "b"])

    def test_clear_difference_is_not_a_tie(self):
        better = _cand(["a", "b", "c"], trials=50, wins=47)   # 0.84
        worse = _cand(["a", "b"], trials=50, wins=30)         # 0.46
        sel = select([better, worse], {}, "fix")
        self.assertEqual(sel.chosen.steps, ["a", "b", "c"])
        self.assertNotIn("并列", sel.why)

    def test_other_task_class_ignored(self):
        sel = select([_cand(["a", "b"], trials=10, wins=10, task_class="other")], {}, "fix")
        self.assertFalse(sel)


if __name__ == "__main__":
    unittest.main()
