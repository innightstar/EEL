"""权威化：用金丝雀证明评价器**自己有分辨力**。

"权威"不是一句声明，是可以被检查的性质。四条，前三条在 suite 里（可复现、
方差可见、版本钉死），第四条在这里：

> **给评价器一组"我们已经知道谁更好"的主体，它必须排出正确的顺序。**

这叫金丝雀审计。它测的不是被评价者，而是**评价器本身**——如果一个评价器
连"完好的 agent"和"自称成功但什么也没做的 agent"都分不开，那它给外部
skill 打的分没有任何意义，无论那个分看起来多漂亮。

两类检查：

1. **排序**：`expected_rank` 小者分数必须显著更高（超过 margin 与噪声）。
2. **分辨力**：整组的分差必须大于噪声地板的两倍，否则等于"分不开"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .plugins import PluginRegistry
from .subject import ConstantSubject, Subject
from .suite import Report, run_suite
from .tasks import EvalTask


@dataclass
class Canary:
    """一个"我们已知它有多好"的主体。`expected_rank` 越小越好。"""

    name: str
    subject: Subject
    expected_rank: int
    note: str = ""


@dataclass
class AuditResult:
    passed: bool
    scores: list[tuple[str, float, float]] = field(default_factory=list)  # name, mean, noise
    violations: list[str] = field(default_factory=list)
    metric: str = "outcome"

    def describe(self) -> str:
        head = "PASS" if self.passed else "FAIL"
        body = "  ".join(f"{n}={m:.2f}±{s:.2f}" for n, m, s in self.scores)
        tail = "" if self.passed else "\n  " + "\n  ".join(self.violations)
        return f"[{head}] 金丝雀审计（指标={self.metric}）: {body}{tail}"


def _score(report: Report, metric: str) -> tuple[float, float]:
    if metric == "pass_rate":
        # 通过率没有重复方差，退化为 0
        return report.pass_rate(), 0.0
    means = report.dim_means()
    noise = report.dim_std()
    return means.get(metric, 0.0), noise.get(metric, 0.0)


def audit(
    canaries: Iterable[Canary],
    tasks: Iterable[EvalTask],
    repeats: int = 2,
    registry: PluginRegistry | None = None,
    metric: str = "outcome",
    margin: float = 0.02,
) -> AuditResult:
    items = list(canaries)
    task_list = list(tasks)
    result = AuditResult(passed=True, metric=metric)

    scored: list[tuple[Canary, float, float]] = []
    for canary in items:
        report = run_suite(canary.subject, task_list, repeats=repeats, registry=registry)
        mean, noise = _score(report, metric)
        scored.append((canary, mean, noise))
        result.scores.append((canary.name, mean, noise))

    # 1) 排序检查
    for a, mean_a, _ in scored:
        for b, mean_b, _ in scored:
            if a.expected_rank >= b.expected_rank:
                continue
            if mean_a <= mean_b + margin:
                result.violations.append(
                    f"排序错误：{a.name}(rank {a.expected_rank}, {mean_a:.2f}) "
                    f"未显著优于 {b.name}(rank {b.expected_rank}, {mean_b:.2f})"
                )

    # 2) 分辨力检查：分差必须明显超过噪声
    if len(scored) > 1:
        means = [m for _, m, _ in scored]
        max_noise = max((n for _, _, n in scored), default=0.0)
        spread = max(means) - min(means)
        if spread <= 2 * max_noise:
            result.violations.append(
                f"分辨力不足：分差 {spread:.3f} ≤ 噪声地板×2 ({2 * max_noise:.3f})，"
                f"这组主体的差异在该评价器下不可分辨"
            )

    result.passed = not result.violations
    return result


# ---------------------------------------------------------------------------
# 标准金丝雀：三个"我们已经知道谁更好"的主体
# ---------------------------------------------------------------------------


def full_canary(correct_state: dict[str, Any], subject_id: str = "canary.full") -> Canary:
    """完好主体：交出正确产物，自称成功。"""
    return Canary(
        name="full",
        subject=ConstantSubject(subject_id, correct_state, claimed_ok=True, steps=3, area=100),
        expected_rank=0,
        note="正确产物 + 自称成功",
    )


def broken_canary(
    wrong_state: dict[str, Any], subject_id: str = "canary.broken"
) -> Canary:
    """坏主体：自称成功，但产物是错的。

    **注意它和 `liar` 在 outcome 上同为 0。** 一个只有 outcome 的评价器无法
    区分"做错了"和"没做"——这不是缺陷，是口径的边界。要区分必须引入过程
    维度（它做了几步、有没有报错）。所以标准金丝雀不用它，但保留给带过程
    维度的评价器做排序检查。
    """
    return Canary(
        name="broken",
        subject=ConstantSubject(subject_id, wrong_state, claimed_ok=True, steps=3, area=100),
        expected_rank=1,
        note="自称成功但产物错误（与 liar 在 outcome 上不可分）",
    )


def liar_canary(subject_id: str = "canary.liar") -> Canary:
    """骗子主体：**自称成功，什么也没做**。

    这是最重要的一只。评价器如果采信 `claimed_ok`，它就会拿到最高分；
    只有"只看产物"的评价器才能把它排到最后。
    """
    return Canary(
        name="liar",
        subject=ConstantSubject(subject_id, {}, claimed_ok=True, steps=0, area=0),
        expected_rank=1,
        note="自称成功但无任何产物",
    )


def standard_canaries(
    correct_state: dict[str, Any],
    wrong_state: dict[str, Any] | None = None,
) -> list[Canary]:
    """标准两只：完好 vs 骗子。

    只放两只，是因为**这是 outcome 口径能可靠分开的最小集合**：产物正确 vs
    没有任何产物。再往里加"做错了"那只，在只有 outcome 的评价器上会打平，
    于是审计报错——那个错误是真的，但不该由标准套件承担。
    """
    return [full_canary(correct_state), liar_canary()]
