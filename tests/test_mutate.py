import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import Asset, AssetKind, AssetSet, Rationale  # noqa: E402
from eel.mutate import (  # noqa: E402
    DROP,
    MERGE,
    REORDER,
    apply,
    evaluate,
    propose,
)
from eel.runner import Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402

NODES = ROOT / "assets" / "nodes"
TASK = {"id": "t", "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
ROUTE = "route.repair-missing-dep"


def _run(assets, task, seed):
    return Runner(assets, demo_toolbox(), run_dir=ROOT / "runs" / "mut").run(task, seed=seed)


class TestPropose(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_exploratory_drops_every_child(self):
        route = self.assets[ROUTE]
        cands = propose(self.assets, [], include_exploratory=True)
        drops = [c for c in cands if c.kind == DROP and c.route_id == ROUTE]
        self.assertEqual(len(drops), len(route.children))
        for c in drops:
            self.assertEqual(len(c.asset.children), len(route.children) - 1)

    def test_original_is_untouched(self):
        before = list(self.assets[ROUTE].children)
        propose(self.assets, [])
        self.assertEqual(list(self.assets[ROUTE].children), before)

    def test_reorder_only_when_no_data_dependency(self):
        cands = propose(self.assets, [], include_exploratory=True)
        assets = self.assets
        for c in cands:
            if c.kind != REORDER:
                continue
            original = assets[c.route_id].children
            changed = [i for i in range(len(original)) if original[i] != c.asset.children[i]]
            i = changed[0]
            a = assets.assets[original[i]]
            b = assets.assets[original[i + 1]]
            # b 不能依赖 a 的输出，否则不允许交换
            self.assertFalse(set(b.reads) & set(a.writes))

    def test_no_exploratory_means_no_candidates_without_traces(self):
        self.assertEqual(propose(self.assets, [], include_exploratory=False), [])


class TestEvaluate(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def tearDown(self):
        import shutil

        shutil.rmtree(ROOT / "runs" / "mut", ignore_errors=True)

    def _candidate_dropping(self, flow_id):
        route = self.assets[ROUTE]
        from eel.mutate import _copy_route

        return type(route) and __import__("eel.mutate", fromlist=["Candidate"]).Candidate(
            kind=DROP, route_id=ROUTE,
            asset=_copy_route(route, [c for c in route.children if c != flow_id]),
            rationale=f"删 {flow_id}",
        )

    def test_dropping_a_needed_flow_makes_route_insufficient(self):
        """删掉验收那一步 → 路线不再自足，必须靠探索兜底。"""
        cand = self._candidate_dropping("flow.tests")
        ev = evaluate(self.assets, cand, [TASK], _run, repeats=1)
        self.assertTrue(ev.attempt.postcondition_failed)
        # 注意 success 仍然是 1.0：探索把活干完了。这正是"不能只看 success"的理由。
        self.assertEqual(ev.attempt.gain_success, 0.0)

    def test_dropping_a_middle_flow_makes_route_insufficient(self):
        cand = self._candidate_dropping("flow.rebuild")
        ev = evaluate(self.assets, cand, [TASK], _run, repeats=1)
        self.assertTrue(ev.attempt.postcondition_failed)

    def test_pairing_uses_same_tasks(self):
        cand = self._candidate_dropping("flow.tests")
        ev = evaluate(self.assets, cand, [TASK, TASK], _run, repeats=2)
        self.assertEqual(ev.attempt.trials, 4)

    def test_unused_route_is_not_evidence(self):
        """改一条从不触发的路线，得不到任何证据——不能算"无增益"。"""
        from eel.mutate import _copy_route

        route = self.assets["route.legacy"]
        cand = type(self._candidate_dropping("flow.tests"))(
            kind=DROP, route_id="route.legacy",
            asset=_copy_route(route, []), rationale="清空一条用不到的路线",
        )
        ev = evaluate(self.assets, cand, [TASK], _run, repeats=1)
        self.assertFalse(ev.applicable)
        self.assertEqual(ev.attempt.trials, 0)

    def test_baseline_exploration_does_not_count_against_candidate(self):
        """基线自己就带探索步时，候选没多探索就不该被判"不自足"。"""
        ok_task = {"id": "ok", "state": {"repo": "demo", "build": "ok"}}
        base = _run(self.assets, ok_task, 0)
        self.assertGreater(base.explore_steps, 0, "前提：该任务基线本身就靠探索")
        # 对 OK 任务没有影响的变异（改另一条任务类的路线）
        from eel.mutate import _copy_route

        route = self.assets[ROUTE]
        cand = type(self._candidate_dropping("flow.tests"))(
            kind=DROP, route_id=ROUTE,
            asset=_copy_route(route, ["flow.install"]), rationale="只留一步",
        )
        ev = evaluate(self.assets, cand, [ok_task], _run, repeats=1)
        self.assertFalse(ev.attempt.postcondition_failed)

    def test_gain_is_positive_when_candidate_cheaper(self):
        # 删掉一个在"已修好"任务上不执行的流：面积应下降且 Q 仍成立
        ok_task = {"id": "ok", "state": {"repo": "demo", "build": "ok"}}
        cand = self._candidate_dropping("flow.tests")
        ev = evaluate(self.assets, cand, [ok_task], _run, repeats=1)
        self.assertGreaterEqual(ev.attempt.gain_area, 0.0)


class TestMerge(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_merge_requires_data_dependency(self):
        from eel.mutate import merge_pair

        # install→rebuild 有依赖
        self.assertIsNotNone(merge_pair(self.assets, "flow.install", "flow.rebuild"))
        # tests→install 没有依赖，不该合
        self.assertIsNone(merge_pair(self.assets, "flow.tests", "flow.install"))

    def test_merged_asset_shape(self):
        from eel.mutate import merge_pair

        merged = merge_pair(self.assets, "flow.install", "flow.rebuild")
        assert merged is not None
        self.assertEqual(merged.action.tool, "compose")
        self.assertEqual(len(merged.action.args["of"]), 2)
        self.assertIn("build", merged.writes)
        self.assertIn("cause", merged.reads)
        # install 产出的 build 被 rebuild 内部消费，不该再跨决策边界
        self.assertNotIn("build", merged.reads, "中间句柄不该再跨决策边界")

    def test_compose_tool_runs_both_actions(self):
        from eel.model import Action
        from eel.tools import demo_toolbox

        box = demo_toolbox()
        state = {"repo": "demo", "build": "broken", "cause": "missing_dep"}
        out = box.call(Action("compose", {"of": [
            {"tool": "install", "args": {}},
            {"tool": "rebuild", "args": {}},
        ]}), state)
        self.assertTrue(out.ok)
        self.assertEqual(state["build"], "ok")

    def test_compose_reports_the_failing_sub_action(self):
        from eel.model import Action
        from eel.tools import demo_toolbox

        box = demo_toolbox()
        out = box.call(Action("compose", {"of": [{"tool": "nope", "args": {}}]}), {})
        self.assertFalse(out.ok)
        self.assertIn("nope", out.note)

    def test_propose_yields_merge_candidates(self):
        cands = propose(self.assets, [], include_exploratory=True)
        merges = [c for c in cands if c.kind == MERGE]
        self.assertTrue(merges)
        for c in merges:
            # 合并候选必须带 1 条主流 + N 条泛化知识
            self.assertGreaterEqual(len(c.extra_assets), 2)
            self.assertTrue(any(a.kind == AssetKind.FLOW for a in c.extra_assets))
            self.assertTrue(any(a.kind == AssetKind.KNOWLEDGE for a in c.extra_assets))
            self.assertTrue(c.preserves_q)

    def test_merge_is_refused_without_a_claim(self):
        """抽象不出说法就不许合并——否则合并等于删知识。"""
        from eel.mutate import plan_merge

        assets = AssetSet.load(NODES)
        bare = assets["flow.rebuild"]
        stripped = Asset.from_dict(bare.to_dict())
        stripped.why = Rationale(claim="", evidence=[])
        patched = assets.__class__(
            assets={**assets.assets, stripped.id: stripped}, roots=list(assets.roots),
        )
        plan = plan_merge(patched, "flow.install", "flow.rebuild")
        self.assertFalse(plan.ok)
        self.assertIn("why.claim", plan.refusal)

    def test_merge_carries_knowledge_and_boundaries(self):
        from eel.mutate import plan_merge

        plan = plan_merge(self.assets, "flow.install", "flow.rebuild",
                          validated_on=["task-a"])
        self.assertTrue(plan.ok)
        self.assertEqual(len(plan.knowledge), 2)
        self.assertEqual(len(plan.moved_claims), 2)
        for k in plan.knowledge:
            self.assertEqual(k.kind, AssetKind.KNOWLEDGE)
        assert plan.merged is not None
        # 合并流的说法必须引用那两条知识，否则"信息没丢"只是一句话
        refs = [e for e in plan.merged.why.evidence if e.startswith("derived_from:")]
        self.assertEqual(len(refs), 2)

    def test_apply_adds_merged_asset(self):
        cand = [c for c in propose(self.assets, [], include_exploratory=True)
                if c.kind == MERGE][0]
        mutated = apply(self.assets, cand)
        for extra in cand.extra_assets:
            self.assertIn(extra.id, mutated.assets)
            self.assertNotIn(extra.id, self.assets.assets, "原对象不该被改动")

    def test_merge_keeps_q_and_saves_area(self):
        cand = [c for c in propose(self.assets, [], include_exploratory=True)
                if c.kind == MERGE and c.route_id == ROUTE][0]
        ev = evaluate(self.assets, cand, [TASK], _run, repeats=1)
        self.assertTrue(ev.applicable)
        self.assertFalse(ev.attempt.postcondition_failed, "两个动作都还在，Q 应成立")
        self.assertGreater(ev.attempt.gain_area, 0.0)


class TestEnvironmentReset(unittest.TestCase):
    """配对评估必须每次 run 前重置环境。

    这个 bug 在 `noise_floor` 修过一次，又在 `mutate.evaluate` 里冒出来一次：
    第一次 run 把仓库修好了，第二次 run 在「已修好的世界」里再修，两边都失败，
    于是 Δ 恒等于 0——所有变异看起来都「无收益」。
    """

    def test_prepare_is_called_before_every_run(self):
        calls: list[str] = []

        def prepare(task):
            calls.append("prepare")
            return {**task, "fresh": len(calls)}

        def run(assets, task, seed):
            from eel.runner import RunResult

            return RunResult(task_id="t", success=True, steps=1, confidence=1.0,
                             deviation=False, area=100, used_assets=["route.r"])

        assets = AssetSet.load(NODES)
        cand = [c for c in propose(assets, []) if c.kind == DROP][0]
        evaluate(assets, cand, [{"id": "t", "state": {}}], run, repeats=2, prepare=prepare)
        # 2 次重复 × (base + cand) = 4 次
        self.assertEqual(len(calls), 4)

    def test_without_reset_a_real_domain_delta_collapses(self):
        """真域上不传 prepare，Δ 会塌成 0（这正是我们踩到的样子）。"""
        import shutil

        from eel.model import Asset
        from eel.realm import RealTask, real_assets, real_toolbox
        from eel.runner import Runner

        root = ROOT / "runs" / "_test" / f"reset-{uuid.uuid4().hex[:6]}"
        assets = real_assets()
        dup = Asset.from_dict(assets["flow.real-verify"].to_dict())
        dup.id = "flow.real-verify-dup"
        assets.assets[dup.id] = dup
        route = Asset.from_dict(assets["route.real-fix"].to_dict())
        route.children = list(route.children) + [dup.id]
        assets.assets[route.id] = route

        trimmed = Asset.from_dict(route.to_dict())
        trimmed.children = route.children[:-1]
        cand = type([c for c in propose(assets, []) if c.kind == DROP][0])(
            kind=DROP, route_id=route.id, asset=trimmed, rationale="删掉冗余 verify")

        task = RealTask(id="repo-wrong_result", defect="wrong_result", root=root).to_dict()

        def run(a, t, seed):
            return Runner(a, real_toolbox(), run_dir=root / "trace").run(t, seed=seed)

        try:
            no_reset = evaluate(assets, cand, [task], run, repeats=1)
            # 不重置时，候选那一次跑在"已修好的仓库"上：路线必然失败，
            # 于是它被误判为"破坏 Q"，所有变异都会因此被拒。
            self.assertTrue(no_reset.attempt.postcondition_failed,
                            "不重置时，候选会被误判为破坏 Q")
            with_reset = evaluate(
                assets, cand, [task], run, repeats=1,
                prepare=lambda t: RealTask(id="repo-wrong_result",
                                           defect="wrong_result", root=root).to_dict())
            self.assertFalse(with_reset.attempt.postcondition_failed)
            self.assertGreater(with_reset.attempt.gain_area, 0.0, "重置后应看到真实收益")
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestApply(unittest.TestCase):
    def test_apply_returns_new_set(self):
        assets = AssetSet.load(NODES)
        cand = [c for c in propose(assets, []) if c.kind == DROP][0]
        mutated = apply(assets, cand)
        self.assertIsNot(mutated, assets)
        self.assertNotEqual(list(mutated[cand.route_id].children),
                            list(assets[cand.route_id].children))


if __name__ == "__main__":
    unittest.main()
