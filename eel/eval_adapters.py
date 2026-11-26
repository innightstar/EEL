"""把我们自己的 AgentSet 适配成 evalkit 的 Subject。

**适配器放在工厂侧，不放在评价侧。** 这条边界很重要：一旦 evalkit 里出现
`from eel.serve import ...`，它就又变成"只能评价自己"了。

两个刻意的设计：

1. **不把 EvalTask 的 checks 转成 TaskContract。** 那会让被评者提前知道验收
   标准，评价就退化成"按给定答案作答"。评价者的断言只对评价者可见。
2. **`claimed_ok` 传的是我们自己说的 DONE。** 评价层不会采信它——这正是
   金丝雀审计要守住的性质。
"""

from __future__ import annotations

from typing import Any

from .evalkit import Observation, Subject
from .manifest import AgentSetManifest
from .serve import DONE, ServeRunner
from .tools import Toolbox


class ServeSubject:
    """一个 AgentSet（特化后的专职 Agent 集合）作为被评价主体。"""

    def __init__(
        self,
        subject_id: str,
        agentset: AgentSetManifest,
        toolbox: Toolbox,
        max_steps: int = 20,
    ) -> None:
        self.id = subject_id
        self.agentset = agentset
        self.toolbox = toolbox
        self.max_steps = max_steps

    def run(self, task: Any, seed: int = 0) -> Observation:
        runner = ServeRunner(self.agentset, self.toolbox, max_steps=self.max_steps)
        # EvalTask.inputs 就是喂给 agent 的现场；评价断言不传下去
        state = dict(getattr(task, "inputs", {}) or {})
        result = runner.run({"id": getattr(task, "id", "task"), "state": state})
        return Observation(
            state=dict(result.state),
            claimed_ok=result.status == DONE,
            steps=result.steps,
            area=0,  # serve 目前不记面积；计成本维度时应改用训练期 runner
            artifacts={},
            error="" if result.status == DONE else result.reason,
        )


def subject_of(
    subject_id: str,
    agentset: AgentSetManifest,
    toolbox: Toolbox,
) -> Subject:
    return ServeSubject(subject_id, agentset, toolbox)
