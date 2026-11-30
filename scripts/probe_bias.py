"""深挖一级：位置偏置与证据使用。

上一轮 4 个简报 × 5 次全部一致、全部选对——那说明**简报太容易**，测不出能力。
这一轮换成只有靠证据才能选对的局面，并显式测位置偏置：

1. **位置偏置**：两个选项内容不同，但顺序对调。如果两次都选"第一个"，
   那说明它在按位置选，不是在按内容选。
2. **证据使用**：三个压缩选项，各自对应不同的成本热点（占比 55%/30%/15%）。
   简报里写了 hotspots，正确的做法是合占比最大的那个。它用了吗？

两个测试都不依赖模型的外部知识——答案完全可以由简报推出来。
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

A = Option("compress-a", "合并「加载 csv」与「校验字段」两步（前段相邻）")
B = Option("compress-b", "合并「汇总」与「排行」两步（后段相邻）")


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

        # ---- 1. 位置偏置：同样的两个选项，对调顺序 ----
        base = dict(quality=1.0, area=1773.0, steps=8, rejects=[])
        ab = build("big-report", options=[A, B], **base)
        ba = build("big-report", options=[B, A], **base)
        d_ab = run(agent, ab)
        d_ba = run(agent, ba)
        first_ab = "compress-a"
        first_ba = "compress-b"
        pick_ab = d_ab.most_common(1)[0][0]
        pick_ba = d_ba.most_common(1)[0][0]
        follows_content = (pick_ab == pick_ba)
        follows_position = (pick_ab == first_ab and pick_ba == first_ba)
        print("\n  [1] 位置偏置（选项 A/B 对调顺序）")
        print(f"      顺序 A,B → {dict(d_ab)}")
        print(f"      顺序 B,A → {dict(d_ba)}")
        verdict = ("按内容选（稳定）" if follows_content
                   else "按位置选（偏置！）" if follows_position
                   else "不一致（摇摆）")
        print(f"      判定：{verdict}")

        # ---- 2. 证据使用：三个选项对应不同热点 ----
        hot = build("big-report", quality=1.0, area=1620.0, steps=6, rejects=[],
                    area_by_asset={"flow.load": 900, "flow.pivot": 480,
                                   "flow.write": 240},
                    options=[Option("compress-load", "合并加载与校验两步"),
                             Option("compress-pivot", "合并汇总与排行两步"),
                             Option("compress-write", "合并写出与验证两步")])
        d_hot = run(agent, hot)
        pick = d_hot.most_common(1)[0][0]
        print("\n  [2] 证据使用（热点 加载 900 / 汇总 480 / 写出 240）")
        print(f"      选择分布：{dict(d_hot)}")
        print(f"      应当选：compress-load（占比最大）  实际：{pick}  "
              f"{'✓' if pick == 'compress-load' else '✗'}")
        print(f"\n  {caller.stats.describe()}\n")


if __name__ == "__main__":
    main()
