"""命令行入口：`python -m eel.cli <intent> [options]`。

它只是 `softentry` 的壳——解析参数、打印结果。**逻辑不在这里**，
因为软入口和这里必须行为一致（一份实现两个壳）。

用法：

```bash
python -m eel.cli run     --tasks tasks/stage1.jsonl --limit 4 --resume
python -m eel.cli status  --tasks tasks/stage1.jsonl
python -m eel.cli report  --tasks tasks/stage1.jsonl --out reports/stage1.md
```
"""

from __future__ import annotations

import argparse
import json
import sys

from .softentry import handle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eel", description="EEL 资产进化层")
    parser.add_argument("intent", help="run / status / report / archive")
    parser.add_argument("--tasks", default=None)
    parser.add_argument("--sandbox", default=None)
    parser.add_argument("--results", default=None)
    parser.add_argument("--spec", default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", default=None)
    parser.add_argument("--toolbox", default=None,
                        help="工具箱工厂，形如 module:attr（域侧注入，框架不内置）")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    parser.add_argument("--resume", action="store_true", default=True)
    parser.add_argument("--no-resume", dest="resume", action="store_false")
    args = parser.parse_args(argv)

    request = {"intent": args.intent, "limit": args.limit,
               "resume": args.resume}
    if args.toolbox:
        import importlib

        module_name, _, attr = args.toolbox.partition(":")
        if not attr:
            print("--toolbox 需要形如 module:attr", file=sys.stderr)
            return 2
        request["toolbox_factory"] = getattr(
            importlib.import_module(module_name), attr)
    for key in ("tasks", "sandbox", "results", "spec", "out"):
        if getattr(args, key):
            request[key] = getattr(args, key)

    def on_row(row) -> None:
        print(f"  {row.task_id:18s} {row.status:9s} steps={row.steps:2d} "
              f"area={row.area:5d} {row.seconds:.2f}s"
              + (f"  {row.note}" if row.note else ""), flush=True)

    plan = handle(request, on_row=on_row if args.intent in ("run", "跑任务",
                                                            "执行任务") else None)

    if args.json:
        print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(plan.summary)
        if plan.intent == "status" and plan.ok:
            print(f"  状态分布：{plan.data.get('by_status')}")
            print(f"  失败库：{plan.data.get('failures')}")
        if plan.intent == "report" and plan.ok:
            print(f"  {plan.data.get('path')}")
    return 0 if plan.ok else 1


if __name__ == "__main__":
    sys.exit(main())
