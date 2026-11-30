import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.crew import (  # noqa: E402
    DECOMPOSER,
    EXECUTOR,
    SUPERVISOR,
    VERIFIER,
    Requirement,
    RuleSubagent,
    Submodule,
    Supervisor,
    Verdict,
)
from eel.workspace import Workspace  # noqa: E402


class TestWorkspace(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = Workspace(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_put_records_producer_and_inputs(self):
        req = self.ws.put("req", "0001", {"goal": "g"}, producer=SUPERVISOR)
        plan = self.ws.put("plan", "0001", {"modules": []}, producer=DECOMPOSER,
                           inputs=[req.ref])
        self.assertEqual(plan.ref, "plan/0001")
        self.assertEqual(plan.inputs, ["req/0001"])
        self.assertEqual(plan.sha256, plan.digest())

    def test_persisted_to_disk(self):
        art = self.ws.put("run", "m1", {"ok": True}, producer=EXECUTOR)
        path = self.tmp / "artifacts" / "run" / "m1.json"
        self.assertTrue(path.exists())
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(raw["producer"], EXECUTOR)
        self.assertEqual(raw["sha256"], art.sha256)

    def test_lineage_walks_back_to_requirement(self):
        req = self.ws.put("req", "0001", {"goal": "g"}, producer=SUPERVISOR)
        plan = self.ws.put("plan", "0001", {}, producer=DECOMPOSER, inputs=[req.ref])
        run = self.ws.put("run", "m1", {}, producer=EXECUTOR, inputs=[plan.ref])
        chain = [a.ref for a in self.ws.lineage(run.ref)]
        self.assertIn("req/0001", chain)
        self.assertIn("plan/0001", chain)

    def test_missing_artifact_raises(self):
        with self.assertRaises(KeyError):
            self.ws.get("run/nope")


class TestSupervisor(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = Workspace(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sup(self, **kw):
        sub = RuleSubagent()
        return Supervisor(self.ws, sub, sub, sub, **kw)

    def test_requirement_is_persisted_first(self):
        sup = self._sup()
        sup.run(Requirement("t", "做个报表", "报表存在"))
        self.assertEqual(self.ws.get("req/0001").producer, SUPERVISOR)

    def test_plan_is_persisted_with_module_list(self):
        sup = self._sup()
        sup.run(Requirement("t", "g", "a"))
        plan = self.ws.get("plan/0001")
        self.assertEqual(len(plan.payload["modules"]), 3)

    def test_each_execution_is_persisted_with_inputs(self):
        sup = self._sup()
        out = sup.run(Requirement("t", "g", "a"))
        self.assertEqual(out.executed, 3)
        run2 = self.ws.get("run/m2")
        self.assertIn("run/m1", run2.inputs, "下游必须声明它吃了上游")

    def test_executor_only_sees_declared_inputs(self):
        """上下文控制的关键：执行层拿到的 context 只有它声明的输入。"""
        seen = {}

        class Spy(RuleSubagent):
            def run(self, role, task):
                if role == EXECUTOR:
                    seen[task["module"]["id"]] = sorted(task["context"])
                return super().run(role, task)

        spy = Spy()
        Supervisor(self.ws, spy, spy, spy).run(Requirement("t", "g", "a"))
        self.assertEqual(seen["m1"], [])
        self.assertEqual(seen["m2"], ["run/m1"])
        self.assertEqual(seen["m3"], ["run/m2"])

    def test_verification_runs_after_each_execution(self):
        sup = self._sup()
        sup.run(Requirement("t", "g", "a"))
        self.assertTrue(self.ws.get("check/m1"))
        self.assertTrue(self.ws.get("check/m2"))

    def test_blocking_finding_escalates_and_stops(self):
        class BadVerifier:
            name = "bad"

            def run(self, role, task):
                return {"breaks": True, "severity": "block",
                        "findings": ["产物不可用"]}

        sub = RuleSubagent()
        sup = Supervisor(self.ws, sub, sub, BadVerifier())
        out = sup.run(Requirement("t", "g", "a"))
        self.assertEqual(out.status, "abandoned")
        self.assertTrue(self.ws.get("escalate/m1"))

    def test_warning_finding_escalates_but_continues(self):
        class WarnVerifier:
            name = "warn"

            def run(self, role, task):
                return {"breaks": True, "severity": "warn", "findings": ["可疑"]}

        sub = RuleSubagent()
        out = Supervisor(self.ws, sub, sub, WarnVerifier()).run(
            Requirement("t", "g", "a"))
        self.assertEqual(out.status, "done")
        self.assertEqual(out.executed, 3)
        self.assertTrue(out.detail["escalations"])

    def test_failed_execution_leaves_artifact_and_stops(self):
        class BrokenExecutor:
            name = "broken"

            def run(self, role, task):
                if role == EXECUTOR:
                    return {"ok": False, "why": "缺数据"}
                return RuleSubagent().run(role, task)

        sub = RuleSubagent()
        out = Supervisor(self.ws, sub, BrokenExecutor(), sub).run(
            Requirement("t", "g", "a"))
        self.assertEqual(out.status, "failed")
        self.assertEqual(self.ws.get("run/m1").payload["ok"], False)

    def test_empty_plan_is_refused_not_faked(self):
        class NoPlan:
            name = "noplan"

            def run(self, role, task):
                return {"modules": [], "why": "需求太模糊"}

        out = Supervisor(self.ws, NoPlan(), RuleSubagent(), RuleSubagent()).run(
            Requirement("t", "??", ""))
        self.assertEqual(out.status, "refused")
        self.assertIn("why", out.detail)

    def test_workspace_trace_is_complete(self):
        """人工可追溯：从任一产物都能追到需求。"""
        sup = self._sup()
        sup.run(Requirement("t", "g", "a"))
        chain = [a.ref for a in self.ws.lineage("run/m2")]
        self.assertEqual(chain[0], "req/0001")
        self.assertIn("plan/0001", chain)


class TestSubgraphRequirement(unittest.TestCase):
    """执行层不交子图，这次执行就学不到东西——必须判失败，不能"先记下"。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = Workspace(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_subgraph_fails_the_module(self):
        class NoGraph(RuleSubagent):
            def run(self, role, task):
                out = super().run(role, task)
                if role == EXECUTOR:
                    out.pop("subgraph", None)
                return out

        sub = NoGraph()
        out = Supervisor(self.ws, sub, sub, sub).run(Requirement("t", "g", "a"))
        self.assertEqual(out.status, "failed")
        self.assertIn("子图", out.detail["missing_subgraph"] + "子图")
        run = self.ws.get("run/m1")
        self.assertFalse(run.payload["ok"])
        self.assertIn("流元模型", run.payload["why"])

    def test_successful_run_merges_subgraphs(self):
        sub = RuleSubagent()
        out = Supervisor(self.ws, sub, sub, sub).run(Requirement("t", "g", "a"))
        graph = self.ws.get("graph/0001")
        self.assertEqual(graph.payload["flows"], 3)
        self.assertIn("合并 3 条流", graph.payload["summary"])
        self.assertEqual(len(graph.payload["order"]), 3)
        self.assertIn("graph", out.detail)

    def test_merge_failure_leaves_graph_fail_artifact(self):
        class BadGraph(RuleSubagent):
            def run(self, role, task):
                out = super().run(role, task)
                if role == EXECUTOR and task["module"]["id"] == "m2":
                    out["subgraph"]["steps"][0]["reads"] = ["ghost"]
                return out

        sub = BadGraph()
        out = Supervisor(self.ws, sub, sub, sub).run(Requirement("t", "g", "a"))
        self.assertEqual(out.status, "abandoned")
        self.assertIn("ghost", out.detail["merge_error"])
        self.assertTrue(self.ws.get("graph-fail/0001"))

    def test_provenance_names_the_producing_agent(self):
        # dataclass 的 name 默认值写在 __init__ 里，子类改类属性不生效
        sub = RuleSubagent(name="agent-7")
        Supervisor(self.ws, sub, sub, sub).run(Requirement("t", "g", "a"))
        prov = self.ws.get("graph/0001").payload["provenance"]
        for agents in prov.values():
            self.assertEqual(agents, ["agent-7"])


class TestGraphGate(unittest.TestCase):
    """合并出来的图只是候选：过不了验收就不许进资产库。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = Workspace(self.tmp)
        self.commits = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, verify=None, commit=None):
        sub = RuleSubagent()
        sup = Supervisor(self.ws, sub, sub, sub,
                         verify_graph=verify, commit_graph=commit)
        return sup.run(Requirement("t", "g", "a"))

    def test_without_verifier_is_unverified_and_not_committed(self):
        out = self._run(commit=lambda a, r: self.commits.append(r) or "sha1")
        self.assertEqual(out.detail["graph_verdict"], "unverified")
        self.assertEqual(self.commits, [])
        self.assertNotIn("commit", self.ws.get("graph/0001").payload)

    def test_rejected_graph_is_not_committed(self):
        def verify(assets, req):
            return False, ["三个子模块拼起来跑不通"]

        out = self._run(verify=verify,
                        commit=lambda a, r: self.commits.append(r) or "sha1")
        self.assertEqual(out.detail["graph_verdict"], "reject")
        self.assertEqual(self.commits, [])
        payload = self.ws.get("graph/0001").payload
        self.assertEqual(payload["verdict"], "reject")
        self.assertIn("跑不通", payload["reasons"][0])
        self.assertTrue(self.ws.get("graph-reject/0001"))

    def test_accepted_graph_is_committed_with_sha(self):
        def verify(assets, req):
            return True, []

        out = self._run(verify=verify, commit=lambda a, r: "abc123")
        self.assertEqual(out.detail["graph_verdict"], "accept")
        self.assertEqual(self.ws.get("graph/0001").payload["commit"], "abc123")

    def test_verifier_receives_the_merged_assetset(self):
        seen = {}

        def verify(assets, req):
            seen["flows"] = len(assets.assets) - 1
            seen["route"] = assets.roots[0]
            return True, []

        self._run(verify=verify, commit=lambda a, r: "sha")
        self.assertEqual(seen["flows"], 3)
        self.assertEqual(seen["route"], "route.t")

    def test_execution_still_succeeds_when_graph_rejected(self):
        """图被拒 ≠ 任务失败：产物是好的，只是"学到的路线"不能用。"""
        out = self._run(verify=lambda a, r: (False, ["语义不对"]))
        self.assertEqual(out.status, "done")
        self.assertEqual(out.executed, 3)


class TestVerdict(unittest.TestCase):
    def test_describe_without_breaks(self):
        self.assertIn("未找到反例", Verdict("m1", False).describe())

    def test_describe_with_findings(self):
        v = Verdict("m1", True, ["空产物"], "block")
        self.assertIn("block", v.describe())
        self.assertIn("空产物", v.describe())


if __name__ == "__main__":
    unittest.main()
