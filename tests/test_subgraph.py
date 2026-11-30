import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.subgraph import (  # noqa: E402
    MergeError,
    Step,
    Subgraph,
    merge,
)


def _sub(agent, module, steps, inputs=(), outputs=()):
    return Subgraph(agent=agent, module=module,
                    steps=[Step(**s) for s in steps],
                    inputs=list(inputs), outputs=list(outputs))


class TestMergeHappyPath(unittest.TestCase):
    def test_two_subgraphs_chain_by_boundary(self):
        a = _sub("agent-a", "m1",
                 [dict(id="s1", tool="csv_load", reads=["workdir"], writes=["raw"])],
                 outputs=["raw"])
        b = _sub("agent-b", "m2",
                 [dict(id="s2", tool="pivot", reads=["raw"], writes=["summary"])],
                 inputs=["raw"], outputs=["summary"])
        assets, report = merge([a, b], route_id="route.t", task_class="t")
        self.assertEqual(report.flows, 2)
        self.assertEqual(len(assets["route.t"].children), 2)
        self.assertEqual(report.deduped, 0)

    def test_provenance_records_which_agent_drew_which_flow(self):
        a = _sub("agent-a", "m1",
                 [dict(id="s1", tool="csv_load", reads=["workdir"], writes=["raw"])])
        _, report = merge([a], route_id="route.t", task_class="t")
        agents = {a for v in report.provenance.values() for a in v}
        self.assertEqual(agents, {"agent-a"})

    def test_identical_steps_are_deduped(self):
        """两个执行层画了同一步：只该是一条流（C8）。"""
        a = _sub("agent-a", "m1",
                 [dict(id="s1", tool="csv_load", reads=["workdir"], writes=["raw"])])
        b = _sub("agent-b", "m2",
                 [dict(id="s1", tool="csv_load", reads=["workdir"], writes=["raw"])])
        _, report = merge([a, b], route_id="route.t", task_class="t")
        self.assertEqual(report.flows, 1)
        self.assertEqual(report.deduped, 1)

    def test_order_hint_wins(self):
        a = _sub("a", "m2", [dict(id="s2", tool="pivot", reads=["raw"], writes=["s"])])
        b = _sub("b", "m1", [dict(id="s1", tool="csv_load", reads=["workdir"],
                                  writes=["raw"])])
        assets, _ = merge([a, b], route_id="route.t", task_class="t",
                          order_hint=["m1", "m2"])
        tools = [assets[c].action.tool for c in assets["route.t"].children]
        self.assertEqual(tools, ["csv_load", "pivot"])


class TestMergeRejects(unittest.TestCase):
    def test_missing_boundary_input_names_the_handle(self):
        a = _sub("a", "m1",
                 [dict(id="s1", tool="pivot", reads=["raw"], writes=["s"])],
                 inputs=["raw"])
        with self.assertRaises(MergeError) as ctx:
            merge([a], route_id="route.t", task_class="t")
        self.assertIn("raw", str(ctx.exception))

    def test_step_reading_unproduced_handle(self):
        a = _sub("a", "m1",
                 [dict(id="s1", tool="pivot", reads=["ghost"], writes=["s"])])
        with self.assertRaises(MergeError) as ctx:
            merge([a], route_id="route.t", task_class="t")
        self.assertIn("ghost", str(ctx.exception))

    def test_two_different_steps_writing_same_handle_conflict(self):
        """两个**不同**步骤写同一句柄 = 冲突：后写的会静默覆盖前面。"""
        a = _sub("a", "m1",
                 [dict(id="s1", tool="csv_load", reads=["workdir"], writes=["raw"]),
                  dict(id="s2", tool="csv_stream", reads=["workdir"], writes=["raw"])])
        with self.assertRaises(MergeError) as ctx:
            merge([a], route_id="route.t", task_class="t")
        self.assertIn("多个步骤写", str(ctx.exception))

    def test_identical_steps_writing_same_handle_is_dedupe_not_conflict(self):
        """内容完全相同的两步是同一条流——去重，不算冲突。"""
        a = _sub("a", "m1",
                 [dict(id="s1", tool="csv_load", reads=["workdir"], writes=["raw"]),
                  dict(id="s2", tool="csv_load", reads=["workdir"], writes=["raw"])])
        assets, report = merge([a], route_id="route.t", task_class="t")
        self.assertEqual(report.deduped, 1)
        self.assertEqual(len(assets["route.t"].children), 1)

    def test_declared_output_never_written(self):
        a = _sub("a", "m1",
                 [dict(id="s1", tool="noop", reads=["workdir"], writes=["x"])],
                 outputs=["y"])
        with self.assertRaises(MergeError) as ctx:
            merge([a], route_id="route.t", task_class="t")
        self.assertIn("y", str(ctx.exception))

    def test_empty_merge_is_rejected(self):
        with self.assertRaises(MergeError):
            merge([], route_id="route.t", task_class="t")

    def test_external_handles_need_no_producer(self):
        a = _sub("a", "m1",
                 [dict(id="s1", tool="csv_load", reads=["workdir", "task"],
                       writes=["raw"])])
        assets, _ = merge([a], route_id="route.t", task_class="t")
        self.assertEqual(len(assets["route.t"].children), 1)


class TestSubgraphPayloads(unittest.TestCase):
    def test_roundtrip(self):
        raw = {"agent": "a", "module": "m1", "inputs": ["raw"], "outputs": ["s"],
               "steps": [{"id": "s1", "tool": "pivot", "reads": ["raw"],
                          "writes": ["s"], "expects": ["s exists"],
                          "claim": "先汇总", "args": {"by": "region"}}]}
        sub = Subgraph.from_dict(raw)
        again = Subgraph.from_dict(sub.to_dict())
        self.assertEqual(again.steps[0].tool, "pivot")
        self.assertEqual(again.steps[0].args, {"by": "region"})
        self.assertEqual(again.outputs, ["s"])

    def test_writes_helper(self):
        sub = _sub("a", "m", [dict(id="s", tool="t", writes=["x", "y"])])
        self.assertEqual(sub.writes(), {"x", "y"})


if __name__ == "__main__":
    unittest.main()
