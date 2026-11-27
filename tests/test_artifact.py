import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.artifact import (  # noqa: E402
    ARCHIVE,
    LOCAL,
    ArtifactStore,
    verify_acceptance,
)
from eel.manifest import compile_agentset  # noqa: E402
from eel.model import AssetSet  # noqa: E402
from eel.serve import ABANDONED, DONE, ServeRunner  # noqa: E402
from eel.task import TaskContract, contract_from_task  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASK_A = {"id": "task-a", "task_class": "dep-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"art-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


def _agentset():
    assets = AssetSet.load(NODES)
    return compile_agentset(
        assets,
        [{"agent_id": "agent.dep", "route_id": "route.repair-missing-dep",
          "task_class": "dep-repair"}],
        set_id="s", factory_commit="abc",
    )


class TestTaskContract(unittest.TestCase):
    def test_satisfied_by_acceptance(self):
        c = TaskContract(id="t", intent="修好构建", acceptance={"build": "ok", "tests": "pass"})
        self.assertTrue(c.satisfied({"build": "ok", "tests": "pass"}))
        self.assertFalse(c.satisfied({"build": "ok"}))

    def test_unmet_reports_expected_and_actual(self):
        c = TaskContract(id="t", intent="x", acceptance={"tests": "pass"})
        detail = c.unmet({})["tests"]
        self.assertEqual(detail["expected"], "pass")
        self.assertIsNone(detail["actual"])
        self.assertIn("不存在", detail["reason"])

    def test_roundtrip(self):
        c = TaskContract(id="t", intent="i", acceptance={"a": 1}, max_steps=5,
                         required_artifacts=["plan"])
        self.assertEqual(TaskContract.from_dict(c.to_dict()), c)

    def test_contract_from_task(self):
        self.assertIsNone(contract_from_task({"id": "t", "state": {}}))
        self.assertEqual(
            contract_from_task({"id": "t", "contract": {"id": "t", "intent": "i"}}).intent, "i"
        )


class TestArtifactStore(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.store = ArtifactStore(self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_put_and_read(self):
        ref = self.store.put(task_id="t1", name="diagnosis", content="缺依赖")
        self.assertEqual(ref.tier, LOCAL)
        self.assertEqual(self.store.read(ref), "缺依赖")
        self.assertTrue(self.store.verify(ref))
        self.assertIn(ref.id, [r.id for r in self.store.index()])

    def test_digest_detects_replacement(self):
        ref = self.store.put(task_id="t1", name="d", content="原始结论")
        (self.workdir / "local" / ref.id).write_text("被替换了", encoding="utf-8")
        self.assertFalse(self.store.verify(ref))
        self.assertTrue(self.store.read(ref))

    def test_touch_promotes_to_archive(self):
        ref = self.store.put(task_id="t1", name="d", content="x")
        promoted = self.store.touch(ref.id, promote_after=1)
        self.assertEqual(promoted.tier, ARCHIVE)
        self.assertTrue((self.workdir / "archive" / ref.id).exists())

    def test_enforce_policy_archives_failed_and_abandoned(self):
        self.store.put(task_id="t1", name="ok", content="a", terminal_state="done")
        self.store.put(task_id="t2", name="bad", content="b", terminal_state="failed")
        self.store.put(task_id="t3", name="gone", content="c", terminal_state="abandoned")
        promoted = self.store.enforce_policy()
        self.assertEqual(len(promoted), 2)
        stats = self.store.stats()
        self.assertEqual(stats["archive"], 2)
        self.assertEqual(stats["local"], 1)

    def test_stats_counts_forced(self):
        self.store.put(task_id="t", name="x", content="y", terminal_state="failed")
        self.assertEqual(self.store.stats()["forced"], 1)


class TestAcceptanceBundle(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.store = ArtifactStore(self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_assertion_only_is_not_enough(self):
        c = TaskContract(id="t", intent="i", acceptance={"build": "ok"},
                         required_artifacts=["diagnosis"])
        ok, problems = verify_acceptance(c, self.store, {"build": "ok"})
        self.assertFalse(ok)
        self.assertTrue(any("缺少证据" in p for p in problems))

    def test_full_bundle_passes(self):
        c = TaskContract(id="t", intent="i", acceptance={"build": "ok"},
                         required_artifacts=["diagnosis"])
        self.store.put(task_id="t", name="diagnosis", content="缺依赖")
        ok, problems = verify_acceptance(c, self.store, {"build": "ok"})
        self.assertTrue(ok, problems)

    def test_replaced_evidence_fails(self):
        c = TaskContract(id="t", intent="i", acceptance={"build": "ok"},
                         required_artifacts=["diagnosis"])
        ref = self.store.put(task_id="t", name="diagnosis", content="缺依赖")
        (self.workdir / "local" / ref.id).write_text("改过了", encoding="utf-8")
        ok, problems = verify_acceptance(c, self.store, {"build": "ok"})
        self.assertFalse(ok)
        self.assertTrue(any("已被替换" in p for p in problems))

    def test_unmet_acceptance_fails_even_with_evidence(self):
        c = TaskContract(id="t", intent="i", acceptance={"tests": "pass"},
                         required_artifacts=["diagnosis"])
        self.store.put(task_id="t", name="diagnosis", content="缺依赖")
        ok, _ = verify_acceptance(c, self.store, {"tests": "unknown"})
        self.assertFalse(ok)


class TestServeWithContract(unittest.TestCase):
    def setUp(self):
        self.agentset = _agentset()

    def test_completed_task_meets_contract(self):
        c = TaskContract(id="task-a", intent="修好构建", acceptance={"build": "ok", "tests": "pass"})
        runner = ServeRunner(self.agentset, demo_toolbox())
        res = runner.run(TASK_A, contract=c)
        self.assertEqual(res.status, DONE)
        self.assertEqual(runner.counters.done, 1)

    def test_unreachable_acceptance_is_abandoned_not_done(self):
        """需求超出这条路线能达成的范围 → 记为放弃，不能伪装成完成。"""
        c = TaskContract(id="task-a", intent="顺手把文档也改了",
                         acceptance={"docs": "updated"})
        runner = ServeRunner(self.agentset, demo_toolbox())
        res = runner.run(TASK_A, contract=c)
        self.assertEqual(res.status, ABANDONED)
        self.assertIn("acceptance unmet", res.reason)
        self.assertEqual(runner.counters.done, 0)
        self.assertEqual(runner.counters.abandoned, 1)
        self.assertEqual(runner.counters.rates()["abandonment_rate"], 1.0)

    def test_budget_exhaustion_is_abandoned(self):
        c = TaskContract(id="task-a", intent="修好构建", acceptance={"build": "ok"},
                         max_steps=1)
        runner = ServeRunner(self.agentset, demo_toolbox())
        res = runner.run(TASK_A, contract=c)
        self.assertEqual(res.status, ABANDONED)
        self.assertIn("step budget exhausted", res.reason)

    def test_abandoned_is_not_counted_as_completion(self):
        c = TaskContract(id="task-a", intent="x", acceptance={"nope": "y"})
        runner = ServeRunner(self.agentset, demo_toolbox())
        for _ in range(3):
            runner.run(TASK_A, contract=c)
        rates = runner.counters.rates()
        self.assertEqual(rates["completion_rate"], 0.0)
        self.assertEqual(rates["abandonment_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
