"""奖励模型命令行：打分、看解释、用反馈训练。

```bash
python -m eel.reward_cli score --ask "介绍一下" --reply "…"
python -m eel.reward_cli explain --ask "…" --reply "…"
python -m eel.reward_cli train
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from .implicit_feedback import load as load_feedback
from .reward import RewardModel, samples_from_feedback


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.reward_cli")
    parser.add_argument("action", choices=("score", "explain", "train",
                                           "status"))
    parser.add_argument("--ask", default="")
    parser.add_argument("--reply", default="")
    parser.add_argument("--feedback", default="runs/qq-bot/feedback.jsonl")
    parser.add_argument("--model", default="runs/qq-bot/reward_model.json")
    parser.add_argument("--min-samples", type=int, default=5)
    args = parser.parse_args(argv)

    model = RewardModel.load(Path(args.model))
    if args.action == "status":
        print({"trained": model.trained, "updated_at": model.updated_at,
               "weights": model.weights})
        return 0
    if args.action == "score":
        print(f"{model.predict(args.ask, args.reply):.3f}")
        return 0
    if args.action == "explain":
        print(f"score {model.predict(args.ask, args.reply):.3f}")
        for name, value, contribution in model.explain(args.ask, args.reply):
            print(f"  {name:22} x={value:3.1f}  w*x={contribution:+.2f}")
        return 0

    rows = load_feedback(Path(args.feedback))
    samples = samples_from_feedback(rows)
    if len(samples) < args.min_samples:
        print(f"样本不足：{len(samples)} 条（至少 {args.min_samples} 条）；"
              f"保持先验权重，不训练。")
        return 0
    stats = model.fit(samples)
    model.save(Path(args.model))
    print(f"已训练：{stats['used']} 条样本；权重已保存 {args.model}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
