"""通用评价层（evalkit）。

**它不 import 任何 eel 模块**——这是它能不能评价别人家 agent 的前提。
有一条测试专门扫这个约束。

四层：

```
subject   被评价对象：一个能"跑一次任务并交出产物"的东西
tasks     任务与断言：评价者视角的验收条件，独立于对象的 schema
plugins   评价维度：可替换的打分器（outcome / process / cost + 外挂）
suite     跑套件：报告 + 噪声地板 + 版本指纹（可复现）
audit     金丝雀审计：证明评价器自己有分辨力
```
"""

from .audit import (
    AuditResult,
    Canary,
    audit,
    broken_canary,
    full_canary,
    liar_canary,
    standard_canaries,
)
from .plugins import (
    BUILTIN,
    CostEvaluator,
    Dimension,
    Evaluator,
    GATES,
    OutcomeEvaluator,
    PluginRegistry,
    ProcessEvaluator,
    apply_gates,
    composite,
)
from .subject import (
    CallableSubject,
    ConstantSubject,
    Observation,
    ScriptedSubject,
    Subject,
)
from .suite import (
    EVALUATOR_VERSION,
    Report,
    TaskResult,
    run_suite,
    run_task,
    same_conclusion,
)
from .tasks import (
    ARTIFACT,
    METRIC,
    STATE,
    Check,
    EvalTask,
    check,
    task,
)

__all__ = [
    "AuditResult", "Canary", "audit", "broken_canary", "full_canary",
    "liar_canary", "standard_canaries",
    "BUILTIN", "GATES", "CostEvaluator", "Dimension", "Evaluator", "OutcomeEvaluator",
    "PluginRegistry", "ProcessEvaluator", "apply_gates", "composite",
    "CallableSubject", "ConstantSubject", "Observation", "ScriptedSubject", "Subject",
    "EVALUATOR_VERSION", "Report", "TaskResult", "run_suite", "run_task",
    "same_conclusion",
    "ARTIFACT", "METRIC", "STATE", "Check", "EvalTask", "check", "task",
]
