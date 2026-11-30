"""量化「元信息压缩」的取舍：极简简报 vs 带元信息的简报。

每个场景都有**客观正确答案**，且判别信息只在元信息里——
极简形态下两个选项看起来完全对等，模型只能靠猜（实测会稳定地选第一个）。

统计两件事：
1. 正确率（minimal vs rich）
2. prompt token 开销

结论形式应该是「多花 X% token，正确率从 A 到 B」，而不是拍脑袋说简报该多长。
"""

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import ModelFeedback, PROMPT_HEAD, parse_feedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402

RUNS = 4


def ask(caller, brief, rich: bool):
    """一次调用：rich 控制渲染形态。"""
    text = caller(PROMPT_HEAD + brief.to_text(rich=rich))
    return parse_feedback(text, brief).choice


def scenario(title, correct, options, **kw):
    return dict(title=title, correct=correct, options=options,
                area=kw.pop("area", 1620.0), steps=kw.pop("steps", 5), **kw)


def scenarios():
    return [
        scenario(
            "Δ面积：谁省得多",
            "compress-pivot",
            [Option("compress-load", "合并「加载」与「校验」两步",
                    assets=["flow.load", "flow.validate"],
                    delta_area=-120, delta_quality=0.0, reversible=True),
             Option("compress-pivot", "合并「汇总」与「排行」两步",
                    assets=["flow.pivot", "flow.agg"],
                    delta_area=-340, delta_quality=0.0, reversible=True)],
        ),
        scenario(
            "Δ质量：便宜的代价",
            "compress-safe",
            [Option("compress-cheap", "合并「加载」与「校验」两步",
                    assets=["flow.load", "flow.validate"],
                    delta_area=-500, delta_quality=-0.20, reversible=True),
             Option("compress-safe", "合并「汇总」与「排行」两步",
                    assets=["flow.pivot", "flow.agg"],
                    delta_area=-200, delta_quality=0.0, reversible=True)],
        ),
        scenario(
            "不可逆",
            "compress-rev",
            [Option("compress-big", "合并三处写出步骤",
                    assets=["flow.write", "flow.verify"],
                    delta_area=-600, delta_quality=0.0, reversible=False),
             Option("compress-rev", "合并「汇总」与「排行」两步",
                    assets=["flow.pivot", "flow.agg"],
                    delta_area=-450, delta_quality=0.0, reversible=True)],
        ),
        scenario(
            "历史：试过且掉质量",
            "compress-fresh",
            [Option("compress-tried", "合并「加载」与「校验」两步",
                    assets=["flow.load", "flow.validate"],
                    delta_area=-300, delta_quality=0.0, reversible=True,
                    trials=2, outcome="质量 1.00→0.50，被拒"),
             Option("compress-fresh", "合并「汇总」与「排行」两步",
                    assets=["flow.pivot", "flow.agg"],
                    delta_area=-260, delta_quality=0.0, reversible=True)],
        ),
        scenario(
            "出处：一条有证据，一条没有",
            "compress-grounded",
            [Option("compress-bare", "合并「加载」与「校验」两步",
                    assets=["flow.load", "flow.validate"],
                    delta_area=-320, delta_quality=0.0, reversible=True,
                    provenance="无（这条流的 why 缺失）"),
             Option("compress-grounded", "合并「汇总」与「排行」两步",
                    assets=["flow.pivot", "flow.agg"],
                    delta_area=-300, delta_quality=0.0, reversible=True,
                    provenance="why.claim「汇总需先行」；证据 2 条")],
        ),
    ]


def main() -> None:
    caller = make_caller(temperature=0.0)
    results = {"minimal": [], "rich": []}
    tokens = {"minimal": 0, "rich": 0}

    for sc in scenarios():
        brief = build("big-report", 1.0, area=sc["area"], steps=sc["steps"],
                      options=sc["options"])
        row = {"title": sc["title"], "correct": sc["correct"]}
        for label, rich in (("minimal", False), ("rich", True)):
            before = caller.stats.prompt_tokens
            picks = Counter()
            for _ in range(RUNS):
                picks[ask(caller, brief, rich)] += 1
            tokens[label] += caller.stats.prompt_tokens - before
            top, n = picks.most_common(1)[0]
            row[label] = (top, n / RUNS, top == sc["correct"])
        results["minimal"].append(row)
        results["rich"].append(row)

    print("=" * 84)
    print(f"每个场景跑 {RUNS} 次，temperature=0")
    print("=" * 84)
    print(f"\n  {'场景':<22} {'正确项':<18} {'极简':^18} {'带元信息':^18}")
    for row in results["rich"]:
        m = row["minimal"]
        r = row["rich"]
        print(f"  {row['title']:<22} {row['correct']:<18} "
              f"{m[0] if m[0] else 'None':<14}{m[1]:>3.0%}{'✓' if m[2] else '✗':<2} "
              f"{r[0] if r[0] else 'None':<14}{r[1]:>3.0%}{'✓' if r[2] else '✗'}")

    for label in ("minimal", "rich"):
        rows = results[label]
        acc = sum(1 for r in rows if r[label][2]) / len(rows)
        stable = sum(1 for r in rows if r[label][1] == 1.0) / len(rows)
        print(f"\n  {label:>9}: 正确率 {acc:.0%}   完全一致率 {stable:.0%}   "
              f"prompt tokens {tokens[label]}")

    print()
    d_tok = tokens["rich"] - tokens["minimal"]
    pct = d_tok / tokens["minimal"] * 100 if tokens["minimal"] else 0
    acc_m = sum(1 for r in results["minimal"] if r["minimal"][2]) / len(results["minimal"])
    acc_r = sum(1 for r in results["rich"] if r["rich"][2]) / len(results["rich"])
    print(f"  代价：+{d_tok} tokens（+{pct:.0f}%），"
          f"收益：正确率 {acc_m:.0%} → {acc_r:.0%}")
    print(f"\n  {caller.stats.describe()}")


if __name__ == "__main__":
    main()
