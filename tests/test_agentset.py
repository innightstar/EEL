import ast
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.manifest import (  # noqa: E402
    SCHEMA_VERSION,
    AgentBoundary,
    AgentManifest,
    AgentSetManifest,
    SchemaIncompatible,
    compile_agent,
    compile_agentset,
)
from eel.model import Asset, AssetSet, Precondition  # noqa: E402
from eel.serve import DONE, FAILED, REFUSED, ServeRunner  # noqa: E402
from eel.tools import StepOutcome, demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

TASK_A = {"id": "task-a", "task_class": "dep-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
TASK_C = {"id": "task-c", "task_class": "conflict-repair",
          "state": {"repo": "demo", "build": "broken", "cause": "dep_conflict"}}


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"as-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


def _imports_of(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level and node.module:
                out.append(node.module)
            elif node.module:
                out.append(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                out.append(alias.name)
    return out


class TestInvalidWhen(unittest.TestCase):
    def test_blocks_entry_even_when_entry_matches(self):
        asset = Asset.from_dict({
            "id": "r", "kind": "route", "entry": {"all_of": ["build == broken"]},
            "invalid_when": ["cause != missing_dep"],
        })
        applies, reason = asset.applies({"build": "broken", "cause": "stale_cache"})
        self.assertFalse(applies)
        self.assertEqual(reason, "invalid_when:cause != missing_dep")
        self.assertTrue(asset.applies({"build": "broken", "cause": "missing_dep"})[0])

    def test_candidate_routes_respects_invalid_when(self):
        assets = AssetSet.load(NODES)
        route = assets["route.repair-cache"]
        route.invalid_when = ["repo == demo"]
        matched = assets.candidate_routes({"build": "broken", "cause": "stale_cache", "repo": "demo"})
        self.assertNotIn("route.repair-cache", matched)
        matched2 = assets.candidate_routes({"build": "broken", "cause": "stale_cache", "repo": "other"})
        self.assertIn("route.repair-cache", matched2)

    def test_entry_basis_includes_invalid_predicates(self):
        assets = AssetSet.load(NODES)
        route = assets["route.repair-cache"]
        route.invalid_when = ["repo == demo"]
        basis = route.entry_basis({"build": "broken", "cause": "stale_cache", "repo": "demo"})
        self.assertIn("invalid:repo == demo", basis)
        self.assertTrue(basis["invalid:repo == demo"])

    def test_serialization_roundtrip(self):
        raw = {
            "id": "x", "kind": "route", "entry": {}, "why": {}, "action": None,
            "expects": {}, "reads": [], "writes": [], "children": [],
            "safe_to_explore": True, "durability": "invariant", "origin": {},
            "invalid_when": ["a == 1"], "version": 1, "notes": "",
        }
        self.assertEqual(Asset.from_dict(raw).to_dict(), raw)


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_compile_locks_only_reachable_assets(self):
        agent = compile_agent(
            self.assets, "route.repair-missing-dep", "agent.dep", "dep-repair",
            regression=["task-a"], factory_commit="abc",
        )
        self.assertEqual(
            set(agent.assets),
            {"route.repair-missing-dep", "flow.install", "flow.rebuild", "flow.tests"},
        )
        self.assertEqual(agent.boundary.task_class, "dep-repair")
        self.assertEqual(agent.factory_commit, "abc")

    def test_locked_snapshot_does_not_follow_factory_changes(self):
        agent = compile_agent(self.assets, "route.repair-missing-dep", "agent.dep", "dep-repair")
        before = agent.locked_assets()["flow.tests"].expects
        self.assets["flow.tests"].expects = {"tests": "broken"}
        self.assertEqual(agent.locked_assets()["flow.tests"].expects, before)

    def test_unsupported_schema_is_refused(self):
        agent = compile_agent(self.assets, "route.repair-missing-dep", "agent.dep", "dep-repair")
        agent.schema = 999
        with self.assertRaises(SchemaIncompatible):
            agent.locked_assets()

    def test_agentset_save_load_roundtrip(self):
        workdir = _workdir()
        try:
            agentset = compile_agentset(
                self.assets,
                [
                    {"agent_id": "agent.dep", "route_id": "route.repair-missing-dep",
                     "task_class": "dep-repair", "regression": ["task-a"]},
                    {"agent_id": "agent.cache", "route_id": "route.repair-cache",
                     "task_class": "cache-repair"},
                ],
                set_id="agentset.build-ops",
                factory_commit="abc",
            )
            path = agentset.save(workdir / "agentset.json")
            loaded = AgentSetManifest.load(path)
            self.assertEqual(loaded.id, "agentset.build-ops")
            self.assertEqual([a.id for a in loaded.agents], ["agent.dep", "agent.cache"])
            self.assertEqual(loaded.schema, SCHEMA_VERSION)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


class TestDispatch(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)
        self.agentset = compile_agentset(
            self.assets,
            [
                {"agent_id": "agent.dep", "route_id": "route.repair-missing-dep",
                 "task_class": "dep-repair"},
                {"agent_id": "agent.generic", "route_id": "route.fix-generic",
                 "task_class": "build-repair"},
            ],
            set_id="s",
        )

    def test_most_specific_wins(self):
        agent = self.agentset.dispatch(TASK_A["state"])
        self.assertEqual(agent.id, "agent.dep")

    def test_no_claim_returns_none(self):
        self.assertIsNone(self.agentset.dispatch({"repo": "x", "build": "ok", "cause": "none"}))

    def test_coverage_stats_counts_multi_and_none(self):
        states = [
            TASK_A["state"],                                   # 两个 agent 都接 → multi
            {"repo": "x", "build": "ok", "cause": "none"},     # 无人接 → none
        ]
        stats = self.agentset.coverage_stats(states)
        self.assertEqual(stats["n"], 2)
        self.assertEqual(stats["multi_claim_rate"], 0.5)
        self.assertEqual(stats["no_claim_rate"], 0.5)


class TestServe(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)
        self.agentset = compile_agentset(
            self.assets,
            [{"agent_id": "agent.dep", "route_id": "route.repair-missing-dep",
              "task_class": "dep-repair"}],
            set_id="agentset.serve",
            factory_commit="abc",
        )

    def test_claims_and_completes_without_touching_factory(self):
        runner = ServeRunner(self.agentset, demo_toolbox())
        res = runner.run(TASK_A)
        self.assertEqual(res.status, DONE)
        self.assertEqual(res.steps, 3)
        self.assertEqual(res.agent_id, "agent.dep")

    def test_out_of_boundary_is_refused(self):
        runner = ServeRunner(self.agentset, demo_toolbox())
        res = runner.run(TASK_C)
        self.assertEqual(res.status, REFUSED)
        self.assertEqual(res.steps, 0)
        self.assertEqual(runner.counters.refused, 1)
        self.assertEqual(runner.counters.rates()["refusal_rate"], 1.0)

    def test_postcondition_failure_is_counted(self):
        box = demo_toolbox()
        box.register("install", lambda state, args: StepOutcome(ok=True, note="reported success"))
        runner = ServeRunner(self.agentset, box)
        res = runner.run(TASK_A)
        self.assertEqual(res.status, FAILED)
        self.assertIn("postcondition unmet", res.reason)
        self.assertEqual(runner.counters.postcondition_failures, 1)
        self.assertEqual(runner.counters.rates()["postcondition_failure_rate"], 1.0)

    def test_tool_failure_counts_as_abort(self):
        box = demo_toolbox()
        box.register("install", lambda state, args: StepOutcome(ok=False, note="boom"))
        runner = ServeRunner(self.agentset, box)
        res = runner.run(TASK_A)
        self.assertEqual(res.status, FAILED)
        self.assertEqual(runner.counters.aborted, 1)


class TestDependencyDirection(unittest.TestCase):
    """AgentSet 可独立部署 = serve 不依赖任何工厂模块。"""

    KERNEL = {"manifest", "model", "tools", "verify", "task"}
    FACTORY = {"trace", "ablation", "runner", "reuse", "ledger", "admission",
               "distill", "conflicts", "lifecycle", "graph", "closure", "store",
               "evaluate", "artifact"}

    def test_serve_imports_only_kernel(self):
        imported = set(_imports_of(ROOT / "eel" / "serve.py"))
        self.assertFalse(imported & self.FACTORY, f"serve 依赖了工厂模块: {imported & self.FACTORY}")
        self.assertTrue(imported <= self.KERNEL | {"__future__", "dataclasses", "typing"},
                        f"serve 引了内核之外的东西: {imported - self.KERNEL}")

    def test_manifest_imports_only_kernel(self):
        imported = set(_imports_of(ROOT / "eel" / "manifest.py"))
        self.assertFalse(imported & self.FACTORY)

    def test_package_init_is_not_eager(self):
        imported = set(_imports_of(ROOT / "eel" / "__init__.py"))
        self.assertEqual(imported, set(), "包初始化不能 eager import，否则 serve 会被迫加载工厂")

    def test_serve_does_not_mention_trace(self):
        src = (ROOT / "eel" / "serve.py").read_text(encoding="utf-8")
        for banned in ("Tracer", ".jsonl", "trace_path", "run_dir"):
            self.assertNotIn(banned, src, f"serve 里出现了训练期概念: {banned}")


if __name__ == "__main__":
    unittest.main()
