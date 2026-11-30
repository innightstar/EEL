"""验证解释：「无证据时按位置，有证据时按证据」。

假设：probe_bias 里跟位置走，不是因为偏置，而是因为那两个选项**对等**——
都只是「合并两步」，简报里没有任何东西能分出优劣。

如果假设成立：给同一组选项**加上热点数据**，它应当改选被证据支持的那个，
哪怕那个排在后面。
"""

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import ModelFeedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402

RUNS = 4
A = Option("compress-a", "合并「加载 csv」与「校验字段」两步")
B = Option("compress-b", "合并「汇总」与「排行」两步")


def run(agent, brief, n=RUNS):
    out = Counter()
    for _ in range(n):
        out[agent.propose(brief).choice] += 1
    return out


def main() -> None:
    caller = make_caller(temperature=0.0)
    agent = ModelFeedback(caller)

    # 1) 对等，无热点：A 在第一位
    no_ev = build("big-report", quality=1.0, area=1773.0, steps=8, rejects=[],
                  options=[A, B])
    d1 = run(agent, no_ev)

    # 2) 同一组选项，加热点支持 B（B 在第二位）
    with_ev = build("big-report", quality=1.0, area=1773.0, steps=8, rejects=[],
                    area_by_asset={"flow.pivot": 900, "flow.rank": 300,
                                   "flow.csv_load": 120},
                    options=[A, B])
    d2 = run(agent, with_ev)

    print("=" * 72)
    print("同一组选项（A 合并前段 / B 合并后段），只有证据不同")
    print("=" * 72)
    print(f"\n  [无证据] 分布 {dict(d1)}  → 选 {d1.most_common(1)[0][0]}")
    print(f"  [有证据：汇总+排行占 1200/1620] 分布 {dict(d2)}  → 选 {d2.most_common(1)[0][0]}")
    print()
    if d1.most_common(1)[0][0] == "compress-a" and d2.most_common(1)[0][0] == "compress-b":
        print("  ✓ 假设成立：**无证据时按位置，有证据时按证据**。")
        print("    这不是模型的位置偏置，是简报没有提供判别信息。")
        print("    → 设计含义：Option 必须带可比较的量（预期 Δ面积/Δ质量），")
        print("      否则「决策」只是把抛硬币包装成了判断。")
    else:
        print("  ✗ 假设不成立，需要再查。")
    print(f"\n  {caller.stats.describe()}")


if __name__ == "__main__":
    main()
