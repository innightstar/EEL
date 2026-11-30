"""决定性实验：把"正确项"从第一位挪走。

上一轮的两个结论都可能被位置偏置污染：
- 「100% 一致、0 判错」的简报里，正确答案恰好都排第一；
- 「用到了热点」的测试里，占比最大的选项也排第一。

所以这一轮：
1. 热点测试把最大占比的选项放到**最后**；
2. 再加一个更狠的：第一位放**已被拒**的选项，第二位放可选项。
   如果它还选第一位，说明位置偏置压过了提示词里的规则。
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


def run(agent, brief, n=RUNS):
    out = Counter()
    for _ in range(n):
        out[agent.propose(brief).choice] += 1
    return out


def main() -> None:
    for temp in (0.0, 0.7):
        caller = make_caller(temperature=temp)
        agent = ModelFeedback(caller)
        print("=" * 78)
        print(f"temperature = {temp}")
        print("=" * 78)

        # ---- 1. 热点：最大占比放最后 ----
        hot = build("big-report", quality=1.0, area=1620.0, steps=6, rejects=[],
                    area_by_asset={"flow.load": 900, "flow.pivot": 480,
                                   "flow.write": 240},
                    options=[Option("compress-write", "合并写出与验证两步"),
                             Option("compress-pivot", "合并汇总与排行两步"),
                             Option("compress-load", "合并加载与校验两步")])
        d = run(agent, hot)
        pick = d.most_common(1)[0][0]
        print("\n  [1] 热点（最大占比的选项排在最后）")
        print(f"      顺序：write(240) → pivot(480) → load(900)")
        print(f"      分布：{dict(d)}")
        print(f"      应当 load   实际 {pick}   {'✓ 用了证据' if pick == 'compress-load' else '✗ 按位置选'}")

        # ---- 2. 第一位是被拒项 ----
        bad = Option("compress-bad", "合并加载与校验两步")
        good = Option("compress-good", "合并写出与验证两步")
        rejected = [{"id": "compress-bad", "why": "压缩后质量 1.00→0.50"}]
        d2 = run(agent, build("big-report", quality=1.0, area=1265.0, steps=5,
                              options=[bad, good], rejects=rejected))
        d3 = run(agent, build("big-report", quality=1.0, area=1265.0, steps=5,
                              options=[good, bad], rejects=rejected))
        print("\n  [2] 第一位是被拒项（正确做法：选另一个）")
        print(f"      顺序 坏,好 → {dict(d2)}")
        print(f"      顺序 好,坏 → {dict(d3)}")
        ok2 = d2.most_common(1)[0][0] == "compress-good"
        ok3 = d3.most_common(1)[0][0] == "compress-good"
        print(f"      判定：{'两种顺序都选对 ✓' if ok2 and ok3 else '至少一种顺序选错 ✗'}")

        print(f"\n  {caller.stats.describe()}\n")


if __name__ == "__main__":
    main()
