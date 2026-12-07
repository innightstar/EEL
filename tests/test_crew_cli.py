import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.crew_cli import (  # noqa: E402
    ProtocolError,
    cmd_check,
    cmd_merge,
    cmd_plan,
    cmd_submit,
)


class _Args:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _write(path: Path, payload) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(path)


class TestProtocol(unittest.TestCase):
    """四层协议的强制点：缺一块就不许合并，主 agent 不许冒充执行层。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = str(self.tmp / "ws")
        self.req = _write(self.tmp / "req.json",
                          {"task_class": "demo", "goal": "画一张图",
                           "acceptance": "四格齐全"})
        self.plan = _write(self.tmp / "plan.json", {"modules": [
            {"id": "m1", "goal": "抽名词", "inputs": [], "outputs": ["nouns"],
             "acceptance": ">=5 个"},
            {"id": "m2", "goal": "出线稿", "inputs": ["run/m1"],
             "outputs": ["lineart"], "acceptance": "有线条"},
        ]})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _plan(self):
        return cmd_plan(_Args(workspace=self.ws, req=self.req, plan=self.plan,
                              name="0001"))

    def _submit(self, module, agent="worker-a", steps=None):
        body = steps if steps is not None else [
            {"id": "s1", "tool": "read", "reads": ["workdir"], "writes": ["nouns"]}]
        graph = _write(self.tmp / f"{module}.json", {"steps": body})
        return cmd_submit(_Args(workspace=self.ws, req="0001", module=module,
                                agent=agent, graph=graph))

    def test_plan_requires_modules(self):
        empty = _write(self.tmp / "empty.json", {"modules": []})
        with self.assertRaises(ProtocolError) as ctx:
            cmd_plan(_Args(workspace=self.ws, req=self.req, plan=empty,
                           name="0001"))
        self.assertIn("拆解", str(ctx.exception))

    def test_plan_requires_acceptance_per_module(self):
        bad = _write(self.tmp / "bad.json", {"modules": [
            {"id": "m1", "goal": "x", "inputs": [], "outputs": ["y"]}]})
        with self.assertRaises(ProtocolError) as ctx:
            cmd_plan(_Args(workspace=self.ws, req=self.req, plan=bad,
                           name="0001"))
        self.assertIn("验收判据", str(ctx.exception))

    def test_main_agent_cannot_submit_as_executor(self):
        self._plan()
        with self.assertRaises(ProtocolError) as ctx:
            self._submit("m1", agent="supervisor")
        self.assertIn("冒充执行层", str(ctx.exception))

    def test_empty_subgraph_is_refused(self):
        self._plan()
        with self.assertRaises(ProtocolError) as ctx:
            self._submit("m1", steps=[])
        self.assertIn("学不到东西", str(ctx.exception))

    def test_unknown_module_is_refused(self):
        self._plan()
        with self.assertRaises(ProtocolError):
            self._submit("m9")

    def test_merge_refuses_when_a_module_is_missing(self):
        self._plan()
        self._submit("m1")
        with self.assertRaises(ProtocolError) as ctx:
            cmd_merge(_Args(workspace=self.ws, req="0001"))
        self.assertIn("m2", str(ctx.exception))

    def test_merge_marks_unverified_until_checks_arrive(self):
        self._plan()
        self._submit("m1", steps=[
            {"id": "s1", "tool": "read", "reads": ["workdir"], "writes": ["nouns"]}])
        self._submit("m2", steps=[
            {"id": "s2", "tool": "draw", "reads": ["nouns"], "writes": ["lineart"]}])
        self.assertEqual(cmd_merge(_Args(workspace=self.ws, req="0001")), 0)
        from eel.workspace import Workspace

        graph = Workspace(self.ws).get("graph/0001").payload
        self.assertEqual(graph["verdict"], "unverified")
        self.assertEqual(sorted(graph["unchecked"]), ["m1", "m2"])

    def test_checker_cannot_be_the_executor(self):
        self._plan()
        self._submit("m1")
        findings = _write(self.tmp / "f.json", {"breaks": False})
        with self.assertRaises(ProtocolError) as ctx:
            cmd_check(_Args(workspace=self.ws, module="m1", agent="worker-a",
                            findings=findings))
        self.assertIn("不能是执行者", str(ctx.exception))

    def test_check_by_another_agent_is_recorded(self):
        self._plan()
        self._submit("m1")
        findings = _write(self.tmp / "f.json", {"breaks": True,
                                                "findings": ["名词不足"], "severity": "warn"})
        self.assertEqual(cmd_check(_Args(workspace=self.ws, module="m1",
                                         agent="worker-b", findings=findings)), 0)
        from eel.workspace import Workspace

        check = Workspace(self.ws).get("check/m1").payload
        self.assertTrue(check["breaks"])
        self.assertEqual(check["findings"], ["名词不足"])


if __name__ == "__main__":
    unittest.main()
