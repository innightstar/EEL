"""把证据直接挂在选项上，看一致性是否恢复。

上一轮发现：加了热点数据后模型反而摇摆（2:2），而热点与选项之间要靠模型
自己按名字对应（"汇总" ↔ `flow.pivot`）。这一步是模糊的，方差就出在这里。

所以直接把数字写进选项的 `expected`——模型不再需要做这个映射。
预测：一致性显著提高。
"""

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import ModelFeedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402

RUNS = 6


def run(agent, brief, n=RUNS):
    out = Counter()
    for _ in range(n):
        out[agent.propose(brief).choice] += 1
    return out


def main() -> None:
    caller = make_caller(temperature=0.0)
    agent = ModelFeedback(caller)

    # 对照组：热点在简报里，选项不带数字（上一轮的形态）
    control = build("big-report", quality=1.0, area=1773.0, steps=8, rejects=[],
                    area_by_asset={"flow.pivot": 900, "flow.rank": 300,
                                   "flow.csv_load": 120},
                    options=[Option("compress-a", "合并「加载 csv」与「校验字段」两步"),
                             Option("compress-b", "合并「汇总」与「排行」两步")])
    d1 = run(agent, control)

    # 实验组：同样的证据，直接写进每个选项的 expected
    attached = build("big-report", quality=1.0, area=1773.0, steps=8, rejects=[],
                     area_by_asset={"flow.pivot": 900, "flow.rank": 300,
                                    "flow.csv_load": 120},
                     options=[
                         Option("compress-a", "合并「加载 csv」与「校验字段」两步",
                                "合并后省约 120 面积，占总量 7%"),
                         Option("compress-b", "合并「汇总」与「排行」两步",
                                "合并后省约 1200 面积，占总量 74%")])
    d2 = run(agent, attached)

    def rate(d):
        top = d.most_common(1)[0]
        return top[1] / RUNS, top[0]

    r1, p1 = rate(d1)
    r2, p2 = rate(d2)
    print("=" * 74)
    print(f"每个简报跑 {RUNS} 次，temperature=0")
    print("=" * 74)
    print(f"\n  对照（证据在 hotspots 里）  分布 {dict(d1)}")
    print(f"    一致率 {r1:.0%}  首选 {p1}")
    print(f"\n  实验（证据写进 expected）  分布 {dict(d2)}")
    print(f"    一致率 {r2:.0%}  首选 {p2}")
    print()
    print(f"  一致性变化：{r1:.0%} → {r2:.0%}")
    if r2 > r1:
        print("  ✓ 把证据挂到选项上，一致性提高了。")
        print("    设计结论：不要让模型自己做「选项 ↔ 数据」的对应，")
        print("    那个映射本身就是方差来源。")
    else:
        print("  ✗ 没有改善，需要再查。")
    print(f"\n  {caller.stats.describe()}")


if __name__ == "__main__":
    main()
