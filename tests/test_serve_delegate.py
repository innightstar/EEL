"""推理期必须支持委派，否则任何含委派流的特化 Agent 都跑不起来。

这一组测试钉住三件事：
1. manifest 编译会**跟随委派边**，把子路由一起锁进快照（否则是结构缺口）；
2. serve 递归执行委派流，切片正确、写回正确、计数正确；
3. 委派目标缺失时记成**结构错误**（failed），而不是悄悄当成功。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.manifest import compile_agent, compile_agentset  # noqa: E402
from eel.model import AssetSet  # noqa: E402
from eel.serve import DONE, FAILED, ServeRunner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

NODES = ROOT / "assets" / "nodes"

BIG_LOG = "构建日志行 " * 200

TASK_BIG = {"id": "big", "task_class": "dep-repair",
            "state": {"repo": "demo", "build": "broken", "cause": "missing_dep",
                      "big_log": True, "log_blob": BIG_LOG}}


class TestManifestFollowsDelegate(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_delegate_target_is_locked(self):
        agent = compile_agent(
            self.assets, "route.heavy-repair", "agent.heavy", "dep-repair"
        )
        # 委派流本身 + 它的子路由 + 子路由的子树
        self.assertIn("flow.delegate-repair", agent.assets)
        self.assertIn("route.repair-missing-dep", agent.assets)
        self.assertIn("flow.install", agent.assets)

    def test_locked_snapshot_can_rebuild_assetset(self):
        agent = compile_agent(
            self.assets, "route.heavy-repair", "agent.heavy", "dep-repair"
        )
        locked = agent.locked_assets()
        self.assertIn("route.repair-missing-dep", locked.assets)


class TestServeDelegation(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)
        self.agentset = compile_agentset(
            self.assets,
            [{"agent_id": "agent.heavy", "route_id": "route.heavy-repair",
              "task_class": "dep-repair"}],
            set_id="s", factory_commit="abc",
        )

    def test_delegated_task_completes(self):
        runner = ServeRunner(self.agentset, demo_toolbox())
        res = runner.run(TASK_BIG)
        self.assertEqual(res.status, DONE, res.reason)
        self.assertEqual(res.agent_id, "agent.heavy")
        # 父层 1 步 + 子层 3 步
        self.assertEqual(res.steps, 4)

    def test_writes_are_merged_back(self):
        runner = ServeRunner(self.agentset, demo_toolbox())
        # ServeRunner 不暴露最终 state，所以用 route 级 Q 间接验证：
        # 若 writes 没回传，route.heavy-repair 的 expects 就不可能成立。
        res = runner.run(TASK_BIG)
        self.assertEqual(res.status, DONE)

    def test_missing_target_is_structural_failure(self):
        agentset = compile_agentset(
            self.assets,
            [{"agent_id": "agent.x", "route_id": "route.heavy-repair",
              "task_class": "dep-repair"}],
            set_id="s2",
        )
        # 手工把子路由从快照里挖掉，模拟"编译期漏了委派边"
        del agentset.agents[0].assets["route.repair-missing-dep"]
        runner = ServeRunner(agentset, demo_toolbox())
        res = runner.run(TASK_BIG)
        self.assertEqual(res.status, FAILED)
        self.assertIn("不在锁定快照", res.reason)
        self.assertEqual(runner.counters.failed, 1)

    def test_delegate_depth_is_bounded(self):
        # 造一个自委派的流，确认不会无限递归
        assets = AssetSet.load(NODES)
        loop = assets["flow.delegate-repair"]
        loop.action.args["route"] = "route.heavy-repair"
        agentset = compile_agentset(
            assets, [{"agent_id": "a", "route_id": "route.heavy-repair",
                      "task_class": "dep-repair"}], set_id="s3",
        )
        runner = ServeRunner(agentset, demo_toolbox())
        res = runner.run(TASK_BIG)
        self.assertEqual(res.status, FAILED)
        self.assertIn("depth", res.reason.lower())


if __name__ == "__main__":
    unittest.main()
