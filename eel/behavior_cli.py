"""行为状态命令行：看一眼它现在累不累，或手动调（调试用）。

```bash
python -m eel.behavior_cli status
python -m eel.behavior_cli set --energy 0.2 --mood -0.4
python -m eel.behavior_cli reset
```
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from .behavior import Behaviour


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.behavior_cli")
    parser.add_argument("action", choices=("status", "set", "reset"))
    parser.add_argument("--path", default="runs/qq-bot/behavior.json")
    parser.add_argument("--energy", type=float, default=None)
    parser.add_argument("--mood", type=float, default=None)
    parser.add_argument("--curiosity", type=float, default=None)
    parser.add_argument("--study", type=float, default=None)
    args = parser.parse_args(argv)

    behaviour = Behaviour(path=Path(args.path))
    if args.action == "status":
        behaviour.relax()
        print(json.dumps(behaviour.snapshot(), ensure_ascii=False, indent=2))
        for action in ("ignore", "terse", "reply", "initiate"):
            pass
        print("\n当前状态下的决策：")
        for label, kw in (("群聊·没点名", dict(addressed=False, question=False,
                                              group=True)),
                          ("群聊·被点名", dict(addressed=True, question=False,
                                              group=True)),
                          ("私聊", dict(addressed=True, question=True,
                                       group=False))):
            action, reason = behaviour.decide(**kw)
            print(f"  {label}: {action}（{reason}）")
        return 0

    if args.action == "reset":
        behaviour.state = type(behaviour.state)()
        behaviour._save()
        print("已重置")
        return 0

    if args.energy is not None:
        behaviour.state.energy = max(0.0, min(1.0, args.energy))
    if args.mood is not None:
        behaviour.state.mood = max(-1.0, min(1.0, args.mood))
    if args.study is not None:
        behaviour.state.study = max(0.0, min(1.0, args.study))
    if args.curiosity is not None:
        behaviour.state.curiosity = max(0.0, min(1.0, args.curiosity))
    behaviour._save()
    print(json.dumps(behaviour.snapshot(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
