"""跑一套任务，产出**带噪声地板**的报告。

权威性的第一层是**可复现**：同主体、同任务、同种子、同评价器版本 → 同结论。
所以报告里必须钉住三样东西，缺一样就没法复核：

```
subject_id · task_ids · evaluator_version · seeds
```

第二层是**方差可见**：每个维度都报均值和标准差。只报均值等于隐藏了不确定度，
而"评价别人的 agent"最容易出的错就是把噪声当成差异。
"""

from __future__ import annotations

import hashlib
import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable

from .plugins import Dimension, PluginRegistry, composite
from .subject import Observation, Subject
from .tasks import EvalTask


EVALUATOR_VERSION = "evalkit-0.1"


@dataclass
class TaskResult:
    task_id: str
    seed: int
    obs: Observation
    checks: dict[str, bool]
    dims: list[Dimension]

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(self.checks.values())

    def score(self) -> float:
        return composite(self.dims)


@dataclass
class Report:
    subject_id: str
    task_ids: list[str]
    seeds: list[int]
    evaluator_version: str = EVALUATOR_VERSION
    plugins: list[str] = field(default_factory=list)
    results: list[TaskResult] = field(default_factory=list)

    # ---- 聚合 ----

    def dim_means(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for name in self.plugins:
            vals = [d.score for r in self.results for d in r.dims if d.name == name]
            out[name] = sum(vals) / len(vals) if vals else 0.0
        return out

    def dim_std(self) -> dict[str, float]:
        """噪声地板：同任务重复跑之间的波动。"""
        out: dict[str, float] = {}
        for name in self.plugins:
            by_task: dict[str, list[float]] = {}
            for r in self.results:
                for d in r.dims:
                    if d.name == name:
                        by_task.setdefault(r.task_id, []).append(d.score)
            spreads = [statistics.pstdev(v) for v in by_task.values() if len(v) > 1]
            out[name] = max(spreads) if spreads else 0.0
        return out

    def pass_rate(self) -> float:
        if not self.results:
            return 0.0
        return sum(1 for r in self.results if r.passed) / len(self.results)

    def breadth(self) -> float:
        """跨任务覆盖：多少比例的任务被真正通过。创新维度的**代理**，非创新本身。"""
        passed_tasks = {r.task_id for r in self.results if r.passed}
        return len(passed_tasks) / len(self.task_ids) if self.task_ids else 0.0

    def fingerprint(self) -> str:
        raw = "|".join([
            self.subject_id, ",".join(self.task_ids), ",".join(map(str, self.seeds)),
            self.evaluator_version,
        ])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    def describe(self) -> str:
        means, noise = self.dim_means(), self.dim_std()
        parts = [f"{k}={means[k]:.2f}±{noise[k]:.2f}" for k in self.plugins]
        return (f"{self.subject_id} [{self.fingerprint()}] "
                f"通过率={self.pass_rate():.2f} 覆盖={self.breadth():.2f} | " + " ".join(parts))


def run_task(
    subject: Subject,
    task: EvalTask,
    seed: int,
    registry: PluginRegistry,
) -> TaskResult:
    obs = subject.run(task, seed=seed)
    checks = task.check(obs)
    dims = registry.evaluate(task, obs)
    return TaskResult(task_id=task.id, seed=seed, obs=obs, checks=checks, dims=dims)


def run_suite(
    subject: Subject,
    tasks: Iterable[EvalTask],
    repeats: int = 1,
    registry: PluginRegistry | None = None,
    seed0: int = 0,
) -> Report:
    reg = registry or PluginRegistry()
    task_list = list(tasks)
    results: list[TaskResult] = []
    seeds: list[int] = []
    for i in range(max(1, repeats)):
        seed = seed0 + i
        seeds.append(seed)
        for task in task_list:
            results.append(run_task(subject, task, seed, reg))
    return Report(
        subject_id=subject.id,
        task_ids=[t.id for t in task_list],
        seeds=seeds,
        plugins=reg.names(),
        results=results,
    )


def same_conclusion(a: Report, b: Report, tol: float = 1e-9) -> tuple[bool, str]:
    """可复现性检查：同指纹的两份报告应该给出同一组数。"""
    if a.fingerprint() != b.fingerprint():
        return False, f"指纹不同（{a.fingerprint()} vs {b.fingerprint()}），不可比"
    am, bm = a.dim_means(), b.dim_means()
    for name in am:
        if abs(am[name] - bm.get(name, 0.0)) > tol:
            return False, f"维度 {name} 不一致：{am[name]:.6f} vs {bm.get(name, 0.0):.6f}"
    return True, "同指纹、同结论"
