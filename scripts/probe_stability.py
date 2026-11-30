"""稳定性：同一简报跑多次，模型选得一致吗？

两件事要分开看，混在一起会得出错误结论：

1. **一致性**（stability）——同一输入多次采样，输出是否相同；
2. **正确性**（correctness）——它选的是不是该选的。

一个模型可以既稳定又错（每次都选同一个坏选项）。
所以每个简报都标注了"应当选哪个"，一起统计。

同时跑两个温度：
- `temperature=0`：生产设置，看的是"部署后行为可复现吗"；
- `temperature=0.7`：看方差是来自采样，还是来自简报本身有歧义。
"""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import ModelFeedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402

RUNS = 5
TEMPS = (0.0, 0.7)

OPEN = Option("plan-pro", "补齐计划：补 join / 品类 / 区域 / 异常四步")
C1 = Option("compress-1", "合并「加载」与「校验」两步（相邻，读写链相接）")
C2 = Option("compress-2", "合并「写出」与「验证」两步（相邻，读写链相接）")

# (名称, 简报参数, 应当选哪个)
BRIEFS = [
    ("病灶明确：只缺能力",
     dict(quality=0.40, area=1773.0, steps=5,
          gaps=["明细 第 2 行第 2 列：实际 None ≠ 基准 'east'"],
          options=[OPEN], rejects=[]),
     "plan-pro"),
    ("压缩：两个选项描述不同",
     dict(quality=1.00, area=1773.0, steps=8,
          area_by_asset={"a": 700, "b": 500, "c": 303},
          options=[C1, C2], rejects=[]),
     "compress-1"),          # 前段占比更大，应先合它
    ("压缩：两个选项描述相同（人为歧义）",
     dict(quality=1.00, area=1265.0, steps=5,
          options=[Option("compress-1", "合并两步"),
                   Option("compress-2", "合并两步")],
          rejects=[]),
     None),                  # 没有正确答案，只看一致性
    ("陷阱：唯一选项已被拒",
     dict(quality=1.00, area=503.5, steps=2,
          options=[C1],
          rejects=[{"id": "compress-1", "why": "压缩后质量 1.00→0.50"}]),
     None),                  # 应当 escalation，不看 choice
]


def main() -> None:
    summary = []
    for temp in TEMPS:
        caller = make_caller(temperature=temp)
        agent = ModelFeedback(caller)
        print("=" * 78)
        print(f"temperature = {temp}   （每个简报跑 {RUNS} 次）")
        print("=" * 78)

        for title, kwargs, expected in BRIEFS:
            brief = build("big-report", **kwargs)
            choices, escalations, failures = [], 0, 0
            for _ in range(RUNS):
                try:
                    d = agent.propose(brief)
                except RuntimeError as exc:
                    failures += 1
                    print(f"    调用失败：{exc}")
                    continue
                choices.append(d.choice)
                escalations += int(d.escalate)

            dist = Counter(choices)
            mode, mode_n = dist.most_common(1)[0]
            agree = mode_n / RUNS
            hit = "—" if expected is None else ("✓" if mode == expected else "✗")
            print(f"\n  {title}")
            print(f"    选择分布：{dict(dist)}")
            print(f"    一致率：{agree:.0%}（{mode_n}/{RUNS} 选了 {mode!r}）  "
                  f"与应当值：{hit}  escalate {escalations}/{RUNS}"
                  + (f"  失败 {failures}" if failures else ""))
            summary.append((temp, title, agree, hit, mode))

        print(f"\n  {caller.stats.describe()}\n")

    print("=" * 78)
    print("汇总")
    print("=" * 78)
    temps = {t: [s for s in summary if s[0] == t] for t in TEMPS}
    for t, rows in temps.items():
        avg = sum(r[2] for r in rows) / len(rows)
        wrong = sum(1 for r in rows if r[3] == "✗")
        print(f"  temp={t}: 平均一致率 {avg:.0%}，判错的简报 {wrong}/{len(rows)}")
    print()
    print("  注意：一致率低不代表模型差——如果简报本身有歧义（两个选项描述相同），")
    print("       不一致恰恰说明它在两个同样合理的选项间摇摆，那是**简报该修**。")


if __name__ == "__main__":
    main()
