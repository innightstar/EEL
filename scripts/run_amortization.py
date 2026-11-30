"""回本点：把"能力投入"和"成本压缩"分开算。

这两笔性质完全不同，混在一起算出来的回本点没有意义：

| 账 | 训练买到了什么 | 能否用面积摊销 |
|---|---|---|
| **能力账** | 从做不成（质量 0）到做成（1.0） | 不能。省下的不是面积，是"根本做不到" |
| **压缩账** | 从 8 步压到 2 步 | 能。省的就是每次的上下文面积 |

所以报告两张表。数字全部真跑，含被拒候选的评估成本。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_big_evolution as big  # noqa: E402
from checks.xlsx_pro import score  # noqa: E402
from eel.amortize import Payback, account, decide  # noqa: E402
from eel.intake import ACCEPT, HUMAN, Proposal, adjudicate, validate_proposal  # noqa: E402
from eel.mutate import MERGE, apply, propose as propose_mutations  # noqa: E402
from eel.spec import compile_spec  # noqa: E402

DATASETS = ("clean", "messy")
COMPRESS_ROUNDS = 8


class Meter:
    """记录累计面积。训练成本 = 所有运行（含被拒候选）的面积之和。"""

    def __init__(self) -> None:
        self.spent = 0.0
        self.runs = 0

    def measure(self, assets) -> tuple[float, float]:
        total_area = 0.0
        total_q = 0.0
        for dataset in DATASETS:
            task = big.task_for(dataset)
            res = big.run(assets, task, 0)
            got, _ = score(Path(task["state"]["workdir"]))
            total_area += res.area
            total_q += got
            self.spent += res.area
            self.runs += 1
        return total_area / len(DATASETS), total_q / len(DATASETS)


def main() -> None:
    meter = Meter()
    current = compile_spec(big.SPEC)

    area_initial, q_initial = meter.measure(current)

    # ---- 阶段 A：补能力（质量 0 → 1） ----
    prop = big.plan_proposal(current)
    problems = validate_proposal(current, prop)
    if problems:
        print("计划不合法：", problems[0])
        return
    result = adjudicate(current, prop, [big.task_for(d) for d in DATASETS],
                        big.run, big.verify, big.prepare)
    meter.spent += (result.area[0] + result.area[1]) * len(DATASETS)
    meter.runs += 2 * len(DATASETS)
    if result.verdict != ACCEPT:
        print("计划被拒：", result.reasons)
        return
    current = prop.assets
    area_after_plan, q_after_plan = meter.measure(current)
    cost_plan = meter.spent

    # ---- 阶段 B：压缩（质量不变，面积下降） ----
    cost_at_compress_start = meter.spent
    for _ in range(COMPRESS_ROUNDS):
        best = None
        for i, cand in enumerate(propose_mutations(current, [], include_exploratory=True)):
            if cand.kind != MERGE:
                continue
            candidate = Proposal(id=f"compress-{i}", author=HUMAN, kind="compress",
                                 rationale=cand.rationale, assets=apply(current, cand))
            if validate_proposal(current, candidate):
                continue
            res = adjudicate(current, candidate, [big.task_for(d) for d in DATASETS],
                             big.run, big.verify, big.prepare)
            meter.spent += (res.area[0] + res.area[1]) * len(DATASETS)
            meter.runs += 2 * len(DATASETS)
            if res.verdict == ACCEPT and (best is None or res.area[1] < best[1]):
                best = (candidate, res.area[1])
        if best is None:
            break
        current = best[0].assets
    area_final, q_final = meter.measure(current)
    cost_compress = meter.spent - cost_at_compress_start

    capability = account("big-report（能力账）", training_area=cost_plan,
                         serve_area_frozen=area_after_plan,
                         serve_area_before=area_initial,
                         training_steps=len(current[current.roots[0]].children))
    compression = account("big-report（压缩账）", training_area=cost_compress,
                          serve_area_frozen=area_final,
                          serve_area_before=area_after_plan,
                          training_steps=len(current[current.roots[0]].children))

    print("=" * 78)
    print("训练期成本（一次性，含被拒候选的评估）")
    print("=" * 78)
    print(f"  补能力阶段：{cost_plan:.0f} 面积")
    print(f"  压缩阶段：  {cost_compress:.0f} 面积")
    print(f"  合计：      {meter.spent:.0f} 面积 / {meter.runs} 次运行")

    print()
    print("=" * 78)
    print("推理期成本与回本点")
    print("=" * 78)
    print(f"  质量：{q_initial:.2f}（解不了） → {q_after_plan:.2f} → {q_final:.2f}")
    print(f"  面积：{area_initial:.1f} → {area_after_plan:.1f} → {area_final:.1f}")
    print()
    print("  " + Payback(accounts=[capability, compression]).describe())
    print()
    print("  能力账的回本点**不算数**：优化前那套根本做不成（质量 0），")
    print("  它省下的不是面积，是「能不能做」。那笔投入只能按业务价值摊销。")
    print("  压缩账的回本点才算数，因为它每次确实少花面积。")

    print()
    print("=" * 78)
    print("训练到哪一档（按预估调用量）")
    print("=" * 78)
    for n in (5, 20, 100, 200, None):
        d = decide(quality_now=q_final, expected_inferences=n,
                   capability=capability, compression=compression)
        label = "未知" if n is None else f"{n} 次"
        print(f"  调用量 {label:>6} → {d.train}")
    print()
    d = decide(quality_now=q_initial, expected_inferences=20,
               capability=capability, compression=compression)
    print("  从零开始（质量 0）且只有 20 次调用：")
    print("  " + d.describe().replace("\n", "\n  "))


if __name__ == "__main__":
    main()
