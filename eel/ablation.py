"""消融、噪声地板、裁决。

三个必须先立的规矩：

1. **先测噪声地板，再谈任何贡献值。** 空消融（什么都不删，重跑同一配置）的方差
   就是你能看见的最小改进量。它比你能动作的最小差异还大时，再多测量都是白花。
2. **配对试验。** 同任务、同 seed，只改目标资产——把任务难度带来的方差消掉。
3. **裁决是字典序，不是加权。** 质量是第一序（不得下降），成本是第二序。
   加权求和允许"用质量换成本"，而资产的存在理由恰恰是"同质更省"。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable

from .cost import MIN_AREA_RELATIVE
from .model import AssetKind, AssetSet
from .runner import RunResult, Runner


@dataclass
class Summary:
    n: int
    success_rate: float
    mean_steps: float
    std_steps: float
    mean_confidence: float
    mean_area: float = 0.0      # 上下文面积均值：比步数更真的成本
    std_area: float = 0.0

    def to_dict(self) -> dict[str, float]:
        return {
            "n": self.n,
            "success_rate": self.success_rate,
            "mean_steps": self.mean_steps,
            "std_steps": self.std_steps,
            "mean_confidence": self.mean_confidence,
            "mean_area": self.mean_area,
            "std_area": self.std_area,
        }


def summarize(results: Iterable[RunResult]) -> Summary:
    runs = list(results)
    if not runs:
        return Summary(0, 0.0, 0.0, 0.0, 0.0)
    succ = [1.0 if r.success else 0.0 for r in runs]
    steps = [float(r.steps) for r in runs]
    areas = [float(r.area) for r in runs]
    return Summary(
        n=len(runs),
        success_rate=sum(succ) / len(succ),
        mean_steps=sum(steps) / len(steps),
        std_steps=statistics.pstdev(steps) if len(steps) > 1 else 0.0,
        mean_confidence=sum(r.confidence for r in runs) / len(runs),
        mean_area=sum(areas) / len(areas),
        std_area=statistics.pstdev(areas) if len(areas) > 1 else 0.0,
    )


@dataclass
class NoiseFloor:
    summary: Summary
    steps_tolerance: float
    success_tolerance: float
    area_tolerance: float = 1e-9

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary.to_dict(),
            "steps_tolerance": self.steps_tolerance,
            "success_tolerance": self.success_tolerance,
            "area_tolerance": self.area_tolerance,
        }

    def describe(self) -> str:
        s = self.summary
        return (
            f"噪声地板: 面积 σ={s.std_area:.1f} (容忍 {self.area_tolerance:.1f}), "
            f"步数 σ={s.std_steps:.2f}, 成功率 σ={self.success_tolerance:.2f}"
        )


def noise_floor(
    runner: Runner,
    task: dict[str, Any],
    repeats: int = 5,
    seed0: int = 0,
    disabled: frozenset[str] = frozenset(),
    prepare: Any = None,
) -> NoiseFloor:
    """空消融：不删任何东西，同一配置重跑 N 次，量它的方差。

    `prepare` 是**环境重置钩子**——对真域它不是可选项。如果任务会改变环境
    （坏仓库被修好了），重跑就是在"已经修好的世界"上再来一次，方差会大得
    毫无意义：实测步数 σ 从 0 涨到 4.24、成功率 σ 0.5。玩具域幂等，所以这个
    问题在玩具域永远看不见。
    """
    results = [
        runner.run(
            prepare() if prepare is not None else task,
            disabled=disabled,
            seed=seed0 + i,
        )
        for i in range(repeats)
    ]
    summary = summarize(results)
    all_same = len({r.success for r in results}) <= 1
    return NoiseFloor(
        summary=summary,
        steps_tolerance=max(summary.std_steps, 1e-9),
        success_tolerance=0.0 if all_same else 0.5,
        area_tolerance=max(
            summary.std_area,
            MIN_AREA_RELATIVE * max(summary.mean_area, 1.0),
            1e-9,
        ),
    )


@dataclass
class PairedAblation:
    asset_id: str
    base: Summary
    ablated: Summary
    mean_delta_steps: float          # base - ablated，正数表示删掉它更费步
    mean_delta_success: float        # base - ablated，正数表示删掉它质量下降
    n_pairs: int
    mean_delta_area: float = 0.0     # base - ablated，正数表示删掉它更费上下文

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "base": self.base.to_dict(),
            "ablated": self.ablated.to_dict(),
            "mean_delta_steps": self.mean_delta_steps,
            "mean_delta_success": self.mean_delta_success,
            "mean_delta_area": self.mean_delta_area,
            "n_pairs": self.n_pairs,
        }


def paired_ablation(
    runner: Runner,
    task: dict[str, Any],
    asset_id: str,
    repeats: int = 5,
    seed0: int = 0,
    prepare: Any = None,
) -> PairedAblation:
    """配对消融：同 seed 跑两次，一次带资产，一次删掉它。

    `prepare` 每次 run 前都要调（两次都调）——否则第二个 run 看到的是第一个
    run 改过的环境，"配对"就名不副实。
    """
    base: list[RunResult] = []
    ablated: list[RunResult] = []
    for i in range(repeats):
        seed = seed0 + i
        base.append(runner.run(prepare() if prepare is not None else task, seed=seed))
        ablated.append(
            runner.run(prepare() if prepare is not None else task,
                       disabled=frozenset({asset_id}), seed=seed)
        )
    d_steps = [b.steps - a.steps for b, a in zip(base, ablated)]
    d_area = [b.area - a.area for b, a in zip(base, ablated)]
    d_succ = [
        (1.0 if b.success else 0.0) - (1.0 if a.success else 0.0)
        for b, a in zip(base, ablated)
    ]
    return PairedAblation(
        asset_id=asset_id,
        base=summarize(base),
        ablated=summarize(ablated),
        mean_delta_steps=sum(d_steps) / len(d_steps) if d_steps else 0.0,
        mean_delta_success=sum(d_succ) / len(d_succ) if d_succ else 0.0,
        n_pairs=len(d_steps),
        mean_delta_area=sum(d_area) / len(d_area) if d_area else 0.0,
    )


def verdict(
    result: PairedAblation,
    floor: NoiseFloor,
) -> tuple[str, str]:
    """字典序裁决：质量不掉是约束，成本更低是目标。

    成本优先用**上下文面积**，步数只在面积数据缺失时（旧 trace）作为代理。
    原因：`3 步 × 8k` 比 `5 步 × 2k` 更贵，但按步数看前者更优——步数会把
    "把全部背景一次注入"的假优化记成收益。

    返回 (动作, 理由)，动作为 keep / cold / revert。
    """
    d_succ = result.mean_delta_success
    d_steps = result.mean_delta_steps
    d_area = result.mean_delta_area
    succ_tol = max(floor.success_tolerance, 1e-9)
    step_tol = max(floor.steps_tolerance, 1e-9)
    area_tol = max(getattr(floor, "area_tolerance", 0.0), 1e-9)

    if d_succ > succ_tol:
        return "keep", f"消融后质量下降 (Δ={d_succ:+.2f}) → 资产承重"
    if d_succ < -succ_tol:
        return "revert", f"消融后质量反而上升 (Δ={d_succ:+.2f}) → 资产有害"

    # 面积优先；两条都算不出差异时再退回步数
    if abs(d_area) > area_tol:
        if d_area < 0:
            return "keep", f"删掉更费上下文 (Δ面积={d_area:+.1f}) → 资产有效省面积"
        return "cold", f"质量不掉但删掉更省上下文 (Δ面积={d_area:+.1f}) → 资产无用"
    if d_steps < -step_tol:
        return "keep", f"删掉更慢 (Δ步={d_steps:+.2f}) → 资产有效省步"
    if d_steps > step_tol:
        return "cold", f"质量不掉但删掉更快 (Δ步={d_steps:+.2f}) → 资产无用，进冷路径"
    return "keep", "差异落在噪声地板内 → 无法区分，保守保留"


def summarize_step_and_cost_tradeoff(
    base: Summary, ablated: Summary
) -> str:
    """给人看的对照：质量与成本分别怎么变。禁止合成单一总分会。"""
    return (
        f"质量 {base.success_rate:.2f} → {ablated.success_rate:.2f} | "
        f"面积 {base.mean_area:.0f} → {ablated.mean_area:.0f} | "
        f"步数 {base.mean_steps:.2f} → {ablated.mean_steps:.2f}"
    )


def dead_asset_sweep(assets: AssetSet, results: Iterable[RunResult]) -> dict[str, list[str]]:
    """零归因淘汰：从未被命中的内部资产 = 死资产。

    这只需要 trace 计数，不需要贡献估计——所以它应该是第一个上线的淘汰机制。
    """
    used: set[str] = set()
    for r in results:
        used.update(r.used_assets)
    dead: list[str] = []
    never_matched: list[str] = []
    for asset in assets.internal():
        if asset.id in used:
            continue
        if asset.kind is AssetKind.ROUTE:
            never_matched.append(asset.id)
        else:
            dead.append(asset.id)
    return {"unused_flows": sorted(dead), "never_matched_routes": sorted(never_matched)}


def revert_candidates(
    runner: Runner,
    tasks: Iterable[dict[str, Any]],
    asset_ids: Iterable[str],
    floor: NoiseFloor,
    repeats: int = 5,
) -> list[tuple[str, str, str]]:
    """批量跑裁决。返回 (asset_id, 动作, 理由)。"""
    finding: list[tuple[str, str, str]] = []
    task_list = list(tasks)
    for asset_id in asset_ids:
        per_task = [
            paired_ablation(runner, task, asset_id, repeats=repeats, seed0=i * 100)
            for i, task in enumerate(task_list)
        ]
        if not per_task:
            continue
        d_succ = sum(p.mean_delta_success for p in per_task) / len(per_task)
        d_steps = sum(p.mean_delta_steps for p in per_task) / len(per_task)
        agg = PairedAblation(
            asset_id=asset_id,
            base=per_task[0].base,
            ablated=per_task[0].ablated,
            mean_delta_steps=d_steps,
            mean_delta_success=d_succ,
            n_pairs=sum(p.n_pairs for p in per_task),
        )
        action, reason = verdict(agg, floor)
        finding.append((asset_id, action, reason))
    return finding
