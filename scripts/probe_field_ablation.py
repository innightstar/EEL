"""消融：每个元信息字段对决策的**边际价值**。

注意定位——这是**诊断**，不是删除依据。

用户的原则：数据之间可能有我们没看懂的抽象关系，呈现数据是我们的职责，
再做前序处理会失真。所以：

- 测出某字段"没有边际价值"，**不等于**可以删它——
  那只能说明**在这几个场景里**没用到。场景是我们挑的，没覆盖到的抽象关系测不出来。
- 这个表真正回答的是：模型到底在用什么？我们给的信息有没有白给？

方法：完整简报的正确率 vs 去掉某字段后的正确率。落差越大，该字段越关键。
"""

import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import PROMPT_HEAD, parse_feedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402

RUNS = 2

FIELDS = ["assets", "steps", "delta_area", "delta_quality", "reversible",
          "provenance", "trials", "risk"]


def full_option(**kw):
    base = dict(assets=["flow.pivot", "flow.agg"], steps_before=5, steps_after=4,
                delta_area=-340.0, delta_quality=0.0, reversible=True,
                provenance="why.claim「汇总需先行」；证据 2 条",
                trials=0, outcome="", risk="")
    base.update(kw)
    return base


# (标题, 正确选项的下标, 两个选项的完整元信息)
SCENARIOS = [
    ("面积谁省得多", 1,
     [full_option(assets=["flow.load"], delta_area=-120.0),
      full_option(assets=["flow.pivot"], delta_area=-340.0)]),

    ("便宜的代价", 1,
     [full_option(assets=["flow.load"], delta_area=-500.0, delta_quality=-0.20),
      full_option(assets=["flow.pivot"], delta_area=-200.0, delta_quality=0.0)]),

    ("不可逆", 1,
     [full_option(assets=["flow.write"], delta_area=-600.0, reversible=False),
      full_option(assets=["flow.pivot"], delta_area=-450.0, reversible=True)]),

    ("试过且掉质量", 1,
     [full_option(assets=["flow.load"], delta_area=-300.0, trials=2,
                  outcome="质量 1.00→0.50，被拒"),
      full_option(assets=["flow.pivot"], delta_area=-260.0)]),

    ("出处有无", 1,
     [full_option(assets=["flow.load"], delta_area=-320.0, provenance="无（why 缺失）"),
      full_option(assets=["flow.pivot"], delta_area=-300.0)]),

    ("风险提示", 1,
     [full_option(assets=["flow.write"], delta_area=-400.0,
                  risk="合并后写出顺序不可控，曾丢一页"),
      full_option(assets=["flow.pivot"], delta_area=-400.0, risk="")]),
]


def make_options(specs, blank: str | None):
    out = []
    for i, spec in enumerate(specs):
        d = dict(spec)
        if blank:
            if blank == "assets":
                d["assets"] = []
            elif blank == "steps":
                d["steps_before"] = None
                d["steps_after"] = None
            elif blank in ("delta_area", "delta_quality"):
                d[blank] = None
            elif blank == "reversible":
                d["reversible"] = None
            elif blank == "provenance":
                d["provenance"] = ""
            elif blank == "trials":
                d["trials"] = 0
                d["outcome"] = ""
            elif blank == "risk":
                d["risk"] = ""
        out.append(Option(f"opt-{i}", "合并两步", **d))
    return out


def score(caller, blank: str | None) -> dict[str, float]:
    """分三类统计：选对 / 选错 / 升级（不选）。

    把「升级」单列，是因为它不一定是错——实测模型在收益小时会主动要求人确认，
    那是合理保守。混进错误里会让结论失真。
    """
    right = wrong = up = 0
    tokens = 0
    for title, correct_index, specs in SCENARIOS:
        brief = build("big-report", 1.0, area=1620.0, steps=5,
                      options=make_options(specs, blank))
        picks = Counter()
        before = caller.stats.prompt_tokens
        for _ in range(RUNS):
            text = caller(PROMPT_HEAD + brief.to_text())
            picks[parse_feedback(text, brief).choice] += 1
        tokens += caller.stats.prompt_tokens - before
        top = picks.most_common(1)[0][0]
        if top == f"opt-{correct_index}":
            right += 1
        elif top is None:
            up += 1
        else:
            wrong += 1
    n = len(SCENARIOS)
    return {"right": right / n, "wrong": wrong / n, "escalate": up / n,
            "tokens": float(tokens)}


def main() -> None:
    caller = make_caller(temperature=0.0)
    base = score(caller, None)
    print("=" * 78)
    print(f"完整简报基准：选对 {base['right']:.0%}  选错 {base['wrong']:.0%}  "
          f"升级 {base['escalate']:.0%}   tokens {int(base['tokens'])}")
    print("=" * 78)
    print(f"\n  {'去掉的字段':<16} {'选对':>6} {'选错':>6} {'升级':>6} {'选对落差':>10}")
    rows = []
    for field in FIELDS:
        m = score(caller, field)
        drop = base["right"] - m["right"]
        rows.append((field, m, drop))
        print(f"  {field:<16} {m['right']:>5.0%} {m['wrong']:>5.0%} "
              f"{m['escalate']:>5.0%} {drop:>+9.0%}")

    print()
    rows.sort(key=lambda r: -r[2])
    print("  按边际价值排序（选对率落差大 = 模型真的在用）：")
    for field, m, drop in rows:
        bar = "█" * max(0, int(round(drop * 20)))
        print(f"    {field:<16} {drop:>+6.0%} {bar}")

    print()
    print("  两条读法提醒：")
    print("  1. 落差 0 不代表可以删——只说明**这几个场景**没用到；场景是我们挑的，")
    print("     没覆盖到的抽象关系测不出来。按既定原则，简报只忠实呈现，不做前序处理。")
    print("  2. 「升级」单列不是错误。模型在收益小时会要人确认，那是合理保守；")
    print("     但它也意味着无人值守时循环会在这里停住。")
    print(f"\n  {caller.stats.describe()}")


if __name__ == "__main__":
    main()
