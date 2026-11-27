"""演示：优化循环的阶段判定。

前半段用真 trace 走判定；后半段用构造的历史演示"两种瓶颈"如何分流——
因为真实历史需要几百次变异才能积累出来，这里只演示状态机的分流逻辑。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.phase import MutationAttempt, assess  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.tools import demo_toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402

RUNS = ROOT / "runs" / "phase"
TASKS = [
    {"id": "p-dep", "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}},
    {"id": "p-cache", "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}},
]


def hr(title: str) -> None:
    print()
    print("=" * 76)
    print(title)
    print("=" * 76)


def main() -> None:
    assets = AssetSet.load(ROOT / "assets" / "nodes")
    runner = Runner(assets, demo_toolbox(), run_dir=RUNS)

    hr("1. 只有 1 次观测 → 样本不足，该继续变异")
    one = [read_trace(runner.run(TASKS[0], seed=0).trace_path)]
    v = assess(assets, one, min_observations=3)
    print(f"  {v.describe()}")

    hr("2. 样本够了（每条流 ≥ 3 次）→ 判定进入哪一段")
    traces = []
    for task in TASKS:
        for i in range(3):
            traces.append(read_trace(runner.run(task, seed=i).trace_path))
    v = assess(assets, traces, min_observations=3, stall_rounds=5)
    print(f"  {v.describe()}")
    print(f"  证据: {v.evidence}")

    hr("3. 变异 5 次，全部在 Q 上失败 → 能力瓶颈")
    attempts = [MutationAttempt(f"mut{i}", postcondition_failed=True, trials=3)
                for i in range(5)]
    v = assess(assets, traces, attempts, min_observations=3, stall_rounds=5)
    print(f"  {v.describe()}")

    hr("4. 变异 5 次，Q 都过但成本没降 → 搜索瓶颈")
    attempts = [MutationAttempt(f"mut{i}", gain_area=0.0, postcondition_failed=False,
                                trials=3) for i in range(5)]
    v = assess(assets, traces, attempts, min_observations=3, stall_rounds=5)
    print(f"  {v.describe()}")

    hr("5. 其中一次拿到增益 → 还没到瓶颈，继续变异")
    attempts = [MutationAttempt(f"mut{i}", postcondition_failed=False, trials=3)
                for i in range(4)] + [MutationAttempt("mut-win", gain_area=35.0, trials=3)]
    v = assess(assets, traces, attempts, min_observations=3, stall_rounds=5)
    print(f"  {v.describe()}")

    print()
    print("  —— 两种瓶颈的处置相反：能力瓶颈加搜索预算没用，搜索瓶颈换模型是浪费。")


if __name__ == "__main__":
    main()
