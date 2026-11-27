"""闭环：变异 → 评估 → 阶段判定。

真跑，不构造数据。目标只有一个：让状态机真的转起来，
而不是停在我上一轮说的"attempts 永远是空的"。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.mutate import evaluate_all, propose  # noqa: E402
from eel.phase import assess  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402

RUNS = ROOT / "runs" / "loop"
TASKS = [
    {"id": "loop-dep", "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}},
    {"id": "loop-cache", "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}},
    {"id": "loop-ok", "state": {"repo": "demo", "build": "ok"}},
]


def hr(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def main() -> None:
    assets = AssetSet.load(ROOT / "assets" / "nodes")

    def run(a, task, seed):
        return Runner(a, demo_toolbox(), run_dir=RUNS).run(task, seed=seed)

    hr("1. 基线：真跑，收 trace")
    traces = []
    for task in TASKS:
        for i in range(3):
            res = run(assets, task, i)
            traces.append(read_trace(res.trace_path))
        print(f"  {task['id']:12s} success={res.success} steps={res.steps} "
              f"area={res.area} explore={res.explore_steps}")

    hr("2. 变异：产出候选（结构提案 + 盲探索）")
    candidates = propose(assets, traces, include_exploratory=True)
    for c in candidates:
        print(f"  {c.describe()}")
    print(f"  共 {len(candidates)} 个候选")

    hr("3. 评估：逐个配对比较（同一批任务、同一批 seed）")
    evaluations = evaluate_all(assets, candidates, TASKS, run, repeats=2)
    for e in evaluations:
        flag = "Q 不自足" if e.attempt.postcondition_failed else "自足"
        knowledge = e.candidate.evidence.get("knowledge") or []
        moved = f"  +知识{len(knowledge)}条" if knowledge else ""
        print(f"  {e.candidate.kind:10s} {e.candidate.rationale[:40]:42s} "
              f"{flag:8s} Δ面积 {e.attempt.gain_area:+7.1f}{moved}")

    hr("4. 合并的账：面积省下来了，信息搬到哪了")
    for e in evaluations:
        if e.candidate.kind != "merge_flows":
            continue
        ev = e.candidate.evidence
        print(f"  {e.candidate.rationale[:52]}")
        print(f"    Δ面积 {e.attempt.gain_area:+.1f}（省的是常驻上下文）")
        print(f"    说法搬到泛化知识：{ev.get('knowledge')}")
        print(f"    继承 invalid_when：{ev.get('inherited_invalid_when') or '（子流原本没有）'}")
    print()
    print("  注意：这些知识**目前没有任何检索入口**——信息保住了，通路还没通。")
    print("  所以「省面积」这件事在账面上成立，在泛用性上取决于检索是否接上。")

    hr("4. 阶段判定：状态机吞下这些 attempt")
    attempts = [e.attempt for e in evaluations]
    verdict = assess(assets, traces, attempts, min_observations=3, stall_rounds=5)
    print(f"  {verdict.describe()}")
    print(f"  证据: {verdict.evidence}")

    hr("5. 结论")
    winners = [e for e in evaluations
               if e.attempt.gain_area > 0 and not e.attempt.postcondition_failed]
    breaking = [e for e in evaluations if e.attempt.postcondition_failed]
    print(f"  可用的变异：{len(winners)} 个（既不破坏 Q，又省面积）")
    for e in winners:
        print(f"    {e.candidate.describe()} → Δ面积 {e.attempt.gain_area:+.1f}")
    print(f"  破坏 Q 的变异：{len(breaking)} 个")
    print("    —— 这些是「路线没有冗余」的证据：每一步都在承担不可替代的作用。")
    print("       它说明该换变异算子（合并/换工具/收窄边界），而不是换模型。")
    print()
    print("  —— 变异器只产候选，上线仍需过准入闸门。这是设计，不是偷懒。")


if __name__ == "__main__":
    main()
