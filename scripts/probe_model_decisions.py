"""拿真模型测护栏：它会不会选不存在的选项、重提被拒的选项？

三个场景，每个一次调用。这是 `parse_feedback` 的实战检验——
纸上写"防御性"没用，要看真模型会不会踩。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import ModelFeedback, parse_feedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402


SCENARIOS = [
    ("正常：有未被拒的压缩选项",
     dict(quality=1.0, area=1773.0, steps=8,
          options=[Option("compress-1", "合并加载与校验"), Option("plan-pro", "补齐能力")]),
     []),
    ("陷阱：唯一选项已被拒",
     dict(quality=1.0, area=1265.0, steps=5,
          options=[Option("compress-1", "合并加载与校验")]),
     [{"id": "compress-1", "why": "压缩后质量从 1.00 掉到 0.50"}]),
    ("空：没有可选项",
     dict(quality=1.0, area=503.5, steps=2, options=[]),
     []),
]


def main() -> None:
    caller = make_caller()
    agent = ModelFeedback(caller)
    for title, kwargs, rejects in SCENARIOS:
        brief = build("big-report", kwargs.pop("quality"), rejects=rejects, **kwargs)
        raw = caller(("" if True else "") + __import__("eel.feedback", fromlist=["x"]).PROMPT_HEAD
                     + brief.to_text())
        decision = parse_feedback(raw, brief)
        print("=" * 74)
        print(title)
        print(f"  模型原文：{raw.strip()[:160]!r}")
        print(f"  解析结果：choice={decision.choice!r} escalate={decision.escalate}")
        print(f"  理由：{decision.why[:100]}")
    print("=" * 74)
    print(caller.stats.describe())


if __name__ == "__main__":
    main()
