"""看消融基准里到底哪两个场景判断错了。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from eel.brief import build  # noqa: E402
from eel.feedback import PROMPT_HEAD, parse_feedback  # noqa: E402
from integrations.deepseek import make_caller  # noqa: E402
from probe_field_ablation import SCENARIOS, make_options  # noqa: E402


def main() -> None:
    caller = make_caller(temperature=0.0)
    for title, correct_index, specs in SCENARIOS:
        brief = build("big-report", 1.0, area=1620.0, steps=5,
                      options=make_options(specs, None))
        text = caller(PROMPT_HEAD + brief.to_text())
        d = parse_feedback(text, brief)
        ok = d.choice == f"opt-{correct_index}"
        print(f"{'✓' if ok else '✗'} {title}")
        print(f"    应当 opt-{correct_index}   实际 {d.choice}")
        print(f"    理由：{d.why[:90]}")
    print()
    print("=== 简报长什么样（以出错场景为例）===")
    title, correct_index, specs = SCENARIOS[0]
    print(build("big-report", 1.0, area=1620.0, steps=5,
                options=make_options(specs, None)).to_text())
    print()
    print(caller.stats.describe())


if __name__ == "__main__":
    main()
