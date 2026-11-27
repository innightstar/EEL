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
from .model import DELEGATE_TOOL, MAX_DELEGATE_DEPTH, AssetSet
from .task import TaskContract
from .tools import Toolbox
from .verify import check_expects, describe_failures


DONE = "done"
REFUSED = "refused"
FAILED = "failed"
ABANDONED = "abandoned"


@dataclass
class _Exec:
    """一次（可能是递归的）执行的内部结果。"""

    ok: bool
    reason: str = ""
    steps: int = 0
    postcondition_failed: bool = False
    unresolved_delegate: bool = False
    budget_exhausted: bool = False


@dataclass
class ServeResult:
    task_id: str
    status: str
    steps: int = 0
    reason: str = ""
    agent_id: str | None = None
    # 终态交给调用方：验收/评价要读产物，而不是只听 status
    state: dict[str, Any] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return self.status == DONE


@dataclass
class ServeCounters:
    """推理期健康度：几个数，无 payload。

    这不是埋点，是监控——和服务的延迟/错误率同一层次。
    `abandoned` 必须独立计数：它是"这类任务收不住"的信号，与"资产不好"无关。
    """

    tasks: int = 0
    done: int = 0
    refused: int = 0
    failed: int = 0
    abandoned: int = 0
    postcondition_failures: int = 0
    aborted: int = 0

    def rates(self) -> dict[str, float]:
        n = max(self.tasks, 1)
        return {
            "refusal_rate": self.refused / n,
            "postcondition_failure_rate": self.postcondition_failures / n,
            "abort_rate": self.aborted / n,
            "abandonment_rate": self.abandoned / n,
            "completion_rate": self.done / n,
        }

    def describe(self) -> str:
        r = self.rates()
        return (
            f"tasks={self.tasks} 完成={self.done} 拒绝={self.refused} "
            f"失败={self.failed} 放弃={self.abandoned} | "
            f"拒绝率={r['refusal_rate']:.2f} Q失败率={r['postcondition_failure_rate']:.2f} "
            f"中止率={r['abort_rate']:.2f} 放弃率={r['abandonment_rate']:.2f}"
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

    def run(
        self,
        task: dict[str, Any],
        contract: TaskContract | None = None,
    ) -> ServeResult:
        self.counters.tasks += 1
        state: dict[str, Any] = dict(task["state"])
        task_id = task["id"]

        agent = self.agentset.dispatch(state)
        if agent is None:
            self.counters.refused += 1
            return ServeResult(task_id, REFUSED, 0, "no agent claims this task")

        budget = contract.max_steps if contract is not None else self.max_steps
        assets = self.locked(agent)
        exec_result = self._run_route(assets, agent.route, state, budget, depth=0)

        if exec_result.unresolved_delegate:
            self.counters.failed += 1
            return ServeResult(task_id, FAILED, exec_result.steps,
                               exec_result.reason, agent.id, dict(state))
        if exec_result.budget_exhausted:
            # 预算耗尽 = 没收敛，不是"工具坏了"——如实记放弃
            return self._abandon(task_id, exec_result.steps, agent.id, state, contract,
                                 "step budget exhausted")
        if not exec_result.ok:
            if exec_result.postcondition_failed:
                self.counters.postcondition_failures += 1
            else:
                self.counters.aborted += 1
            self.counters.failed += 1
            return ServeResult(task_id, FAILED, exec_result.steps, exec_result.reason,
                               agent.id, dict(state))

        # 任务级验收：跑完了不等于做成了。没满足就如实记为"放弃"，不伪装成完成。
        if contract is not None and not contract.satisfied(state):
            return self._abandon(task_id, exec_result.steps, agent.id, state, contract,
                                 "acceptance unmet")

        self.counters.done += 1
        return ServeResult(task_id, DONE, exec_result.steps, "", agent.id, dict(state))

    # ------------------------------------------------------------------
    # 执行内核：普通流直接调用，委派流递归进子路由
    # ------------------------------------------------------------------

    def _run_route(
        self,
        assets: AssetSet,
        route_id: str,
        state: dict[str, Any],
        budget: int,
        depth: int,
    ) -> "_Exec":
        steps = 0
        for asset in assets.traverse(route_id):
            if asset.action is None:
                continue
            # 与训练期 Runner 保持同一语义：入口条件不满足的流**跳过**，不算失败。
            # 两套执行器分歧过一次——训练期能修 test_file_bug，推理期却直接挂，
            # 因为这里漏了这条判断。真域 + serve 才把它暴露出来。
            if asset.entry and not asset.entry.is_empty() and not asset.entry.matches(state):
                continue
            if steps >= budget:
                return _Exec(False, "step budget exhausted", steps, budget_exhausted=True)

            if asset.action.tool == DELEGATE_TOOL:
                sub_route = str(asset.action.args.get("route", ""))
                if depth >= MAX_DELEGATE_DEPTH:
                    return _Exec(False, f"delegate depth exceeded at {sub_route}", steps)
                if sub_route not in assets:
                    # 锁定快照没有子路由 = 编译时就漏了。这是结构错误，不能当成运行失败。
                    return _Exec(
                        False,
                        f"delegate target {sub_route!r} 不在锁定快照里（编译期漏了委派边）",
                        steps,
                        unresolved_delegate=True,
                    )
                sub_state = {h: state[h] for h in asset.reads if h in state}
                sub = self._run_route(assets, sub_route, sub_state, budget - steps, depth + 1)
                steps += 1            # 委派本身也是一步决策
                steps += sub.steps
                if not sub.ok:
                    return _Exec(
                        False, f"delegated {sub_route}: {sub.reason}", steps,
                        postcondition_failed=sub.postcondition_failed,
                        unresolved_delegate=sub.unresolved_delegate,
                        budget_exhausted=sub.budget_exhausted,
                    )
                for handle in asset.writes:
                    if handle in sub_state:
                        state[handle] = sub_state[handle]
            else:
                outcome = self.toolbox.call(asset.action, state)
                steps += 1
                if not outcome.ok:
                    return _Exec(False, f"flow failed: {outcome.note}", steps)

            if asset.expects:
                ok, failures = check_expects(asset.expects, state)
                if not ok:
                    return _Exec(
                        False,
                        f"postcondition unmet: {describe_failures(failures)}",
                        steps,
                        postcondition_failed=True,
                    )

        route_asset = assets[route_id]
        if route_asset.expects:
            ok, failures = check_expects(route_asset.expects, state)
            if not ok:
                return _Exec(
                    False,
                    f"route contract unmet: {describe_failures(failures)}",
                    steps,
                    postcondition_failed=True,
                )
        return _Exec(True, "", steps)

    def _abandon(
        self,
        task_id: str,
        steps: int,
        agent_id: str,
        state: dict[str, Any],
        contract: TaskContract | None,
        why: str,
    ) -> ServeResult:
        self.counters.abandoned += 1
        detail = contract.describe_unmet(state) if contract is not None else "no contract"
        return ServeResult(task_id, ABANDONED, steps, f"{why}: {detail}", agent_id,
                           dict(state))
