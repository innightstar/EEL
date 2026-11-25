"""serve：推理期运行时。

这是"训练/推理"拆分的推理侧。和工厂的区别只有一件事：**没有测量**。

保留：
- 边界判定（entry + invalid_when）—— 这是安全契约，不是测量
- 后置条件校验 —— 单步 O(1)，把"工具假成功"变成可见失败
- 三个计数器 —— 监控，不是埋点（无 payload、无 trace）

剥离：
- trace / 候选集 / propensity / 置信 / 归因 / 消融 / 账本 / 准入 / 蒸馏

**依赖方向是这条设计的核心断言**：本模块只 import model / verify / tools。
如果哪天有人在这里 import 了 trace 或 ablation，这个 AgentSet 就不再是
"可独立部署的产物"了——所以有一条测试用 AST 扫这个文件的 import。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .manifest import AgentManifest, AgentSetManifest
from .model import AssetSet
from .tools import Toolbox
from .verify import check_expects, describe_failures


DONE = "done"
REFUSED = "refused"
FAILED = "failed"


@dataclass
class ServeResult:
    task_id: str
    status: str
    steps: int = 0
    reason: str = ""
    agent_id: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status == DONE


@dataclass
class ServeCounters:
    """推理期健康度：三个数，无 payload。

    这不是埋点，是监控——和服务的延迟/错误率同一层次。
    """

    tasks: int = 0
    done: int = 0
    refused: int = 0
    failed: int = 0
    postcondition_failures: int = 0
    aborted: int = 0

    def rates(self) -> dict[str, float]:
        n = max(self.tasks, 1)
        return {
            "refusal_rate": self.refused / n,
            "postcondition_failure_rate": self.postcondition_failures / n,
            "abort_rate": self.aborted / n,
            "completion_rate": self.done / n,
        }

    def describe(self) -> str:
        r = self.rates()
        return (
            f"tasks={self.tasks} 完成={self.done} 拒绝={self.refused} 失败={self.failed} | "
            f"拒绝率={r['refusal_rate']:.2f} Q失败率={r['postcondition_failure_rate']:.2f} "
            f"中止率={r['abort_rate']:.2f}"
        )


class ServeRunner:
    """推理期执行器。不写 trace，不评估，不归因。"""

    def __init__(
        self,
        agentset: AgentSetManifest,
        toolbox: Toolbox,
        max_steps: int = 20,
    ) -> None:
        self.agentset = agentset
        self.toolbox = toolbox
        self.max_steps = max_steps
        self.counters = ServeCounters()
        self._locked: dict[str, AssetSet] = {}

    # ------------------------------------------------------------------

    def locked(self, agent: AgentManifest) -> AssetSet:
        if agent.id not in self._locked:
            self._locked[agent.id] = agent.locked_assets()
        return self._locked[agent.id]

    def matches(self, task: dict[str, Any]) -> tuple[bool, str]:
        agent = self.agentset.dispatch(task["state"])
        if agent is None:
            return False, "no agent claims this task"
        return True, agent.id

    def run(self, task: dict[str, Any]) -> ServeResult:
        self.counters.tasks += 1
        state: dict[str, Any] = dict(task["state"])
        task_id = task["id"]

        agent = self.agentset.dispatch(state)
        if agent is None:
            self.counters.refused += 1
            return ServeResult(task_id, REFUSED, 0, "no agent claims this task")

        assets = self.locked(agent)
        steps = 0
        for asset in assets.traverse(agent.route):
            if asset.action is None:
                continue
            if steps >= self.max_steps:
                self.counters.aborted += 1
                self.counters.failed += 1
                return ServeResult(task_id, FAILED, steps, "step budget exhausted", agent.id)

            outcome = self.toolbox.call(asset.action, state)
            steps += 1
            if not outcome.ok:
                self.counters.aborted += 1
                self.counters.failed += 1
                return ServeResult(task_id, FAILED, steps, f"flow failed: {outcome.note}", agent.id)

            if asset.expects:
                ok, failures = check_expects(asset.expects, state)
                if not ok:
                    self.counters.postcondition_failures += 1
                    self.counters.failed += 1
                    return ServeResult(
                        task_id, FAILED, steps,
                        f"postcondition unmet: {describe_failures(failures)}", agent.id,
                    )

        # 路线级契约就是"这个 Agent 有没有完成它承诺的终态"
        route_asset = assets[agent.route]
        if route_asset.expects:
            ok, failures = check_expects(route_asset.expects, state)
            if not ok:
                self.counters.postcondition_failures += 1
                self.counters.failed += 1
                return ServeResult(
                    task_id, FAILED, steps,
                    f"route contract unmet: {describe_failures(failures)}", agent.id,
                )

        self.counters.done += 1
        return ServeResult(task_id, DONE, steps, "", agent.id)
