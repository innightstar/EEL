"""演示：主动优化 vs 变异，用真 trace 说话。

先跑一批真任务，收集真 trace，然后让优化器读它们、指出可定点改进的地方。
如果它提不出东西，那也是结论：说明浪费不在可归因的四条规则内，那时才轮到变异。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.optimize import analyze, report  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402

RUNS = ROOT / "runs" / "opt"
TASKS = [
    {"id": "opt-dep", "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}},
    {"id": "opt-cache", "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}},
    {"id": "opt-ok", "state": {"repo": "demo", "build": "ok"}},
]


def hr(title: str) -> None:
    print()
    print("=" * 74)
    print(title)
    print("=" * 74)


def main() -> None:
    assets = AssetSet.load(ROOT / "assets" / "nodes")
    runner = Runner(assets, demo_toolbox(), run_dir=RUNS)

    hr("1. 收集真 trace")
    traces = []
    for task in TASKS:
        for i in range(3):
            res = runner.run(task, seed=i)
            traces.append(read_trace(res.trace_path))
        print(f"  {task['id']:10s} 跑 3 次，success={res.success} steps={res.steps} "
              f"area={res.area}")

    hr("2. 主动优化：从 trace 里定位浪费")
    proposals = analyze(assets, traces, min_observations=3)
    print(report(proposals))
    print()
    for p in proposals:
        print(f"  证据: {p.evidence}")
        print(f"  验证方式: {p.verify}")
        print()

    hr("3. 面积分布（解释为什么是这些提案）")
    area: dict[str, int] = {}
    for records in traces:
        for rec in records:
            if rec.asset_id and rec.outcome != "skipped":
                area[rec.asset_id] = area.get(rec.asset_id, 0) + (rec.context_tokens or 0)
    total = sum(area.values()) or 1
    for aid, value in sorted(area.items(), key=lambda kv: -kv[1]):
        print(f"  {aid:26s} {value:6d}  ({value / total:5.1%})")

    print()
    print("  —— 如果这里提不出提案，说明浪费不在可归因范围内，才轮到变异去盲搜。")


if __name__ == "__main__":
    main()
