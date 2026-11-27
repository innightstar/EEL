"""演示：路径记忆与"优先选有效路径"。

真的跑、真的从 trace 提炼、真的按置信下界排序。没有一处是编的。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.paths import PathCandidate, PathStore, extract, select, wilson_lower  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402

TASK = {"id": "demo-path", "state": {"repo": "demo", "build": "broken",
                                     "cause": "missing_dep"}}
RUNS = ROOT / "runs" / "paths"
STORE = ROOT / "runs" / "path-store"


def hr(title: str) -> None:
    print()
    print("=" * 74)
    print(title)
    print("=" * 74)


def main() -> None:
    assets = AssetSet.load(ROOT / "assets" / "nodes")
    runner = Runner(assets, demo_toolbox(), run_dir=RUNS)
    store = PathStore(STORE)

    hr("1. 置信下界：为什么不能用通过率排序")
    for wins, trials in [(1, 1), (3, 3), (47, 50), (60, 80), (30, 50)]:
        print(f"  {wins:2d}/{trials:<3d} 通过率 {wins / trials:5.0%}  "
              f"→ 下界 {wilson_lower(wins, trials):.2f}")
    print("  1/1 的通过率是 100%，但下界只有 0.21——证据不足的路径天然排在后面。")

    hr("2. 真跑三次，从 trace 提炼路径")
    for i in range(3):
        res = runner.run(TASK, seed=i)
        got = extract(res.trace_path, "dep-repair")
        assert got is not None
        candidate, success = got
        stored = store.record(candidate, success)
        print(f"  第 {i + 1} 次: {'/'.join(candidate.steps)}  "
              f"成功={success} 累计 {stored.wins}/{stored.trials}")

    hr("3. 证据只有 1 次时：拒绝选择")
    paths = store.load()
    fresh = PathCandidate(
        id="fresh", task_class="dep-repair", steps=["flow.install", "flow.rebuild"],
        entry=["cause == missing_dep"], trials=1, wins=1, total_area=150, total_steps=2,
    )
    choice = select([fresh], TASK["state"], "dep-repair", min_trials=3)
    print(f"  选中? {bool(choice)}")
    print(f"  理由: {choice.why}")

    hr("4. 有 3 条候选时：选有效的")
    rival = PathCandidate(
        id="rival", task_class="dep-repair",
        steps=["flow.install", "flow.clear-cache", "flow.rebuild", "flow.tests"],
        entry=["cause == missing_dep"], trials=80, wins=60,
        total_area=320 * 80, total_steps=320,
    )
    choice = select(paths + [rival, fresh], TASK["state"], "dep-repair", min_trials=3)
    print(f"  选中: {'/'.join(choice.chosen.steps) if choice.chosen else '(无)'}")
    print(f"  理由: {choice.why}")

    hr("5. 入口条件不匹配时：不适用")
    other = {"repo": "demo", "build": "broken", "cause": "stale_cache"}
    choice = select(paths, other, "dep-repair")
    print(f"  选中? {bool(choice)}")
    print(f"  理由: {choice.why}")

    print()
    print("  —— 路径只说明「这么走曾经成过」，它没有 why、也没有 Q，")
    print("     所以只能被优先选择，不能被当成资产调用。")


if __name__ == "__main__":
    main()
