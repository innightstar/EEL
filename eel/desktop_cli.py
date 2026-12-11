"""桌面操作命令行：`python -m eel.desktop <cmd>`。

agent 通过 pwsh 调它；每条命令都写审计日志。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from .desktop import (
    Audit,
    Action,
    click,
    drag,
    focus,
    key,
    list_windows,
    move,
    parse_key,
    screenshot,
    scroll,
    screen_size,
)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.desktop",
                                     description="Windows 桌面操作")
    parser.add_argument("action", choices=(
        "shot", "windows", "focus", "move", "click", "drag", "scroll",
        "type", "key", "size"))
    parser.add_argument("--out", default="runs/shot.png")
    parser.add_argument("--all-screens", action="store_true",
                        help="拼多屏截图（坐标会与点击不一致，慎用）")
    parser.add_argument("--title", default="")
    parser.add_argument("--x", type=int, default=0)
    parser.add_argument("--y", type=int, default=0)
    parser.add_argument("--x2", type=int, default=0)
    parser.add_argument("--y2", type=int, default=0)
    parser.add_argument("--button", default="left",
                        choices=("left", "right", "middle"))
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--amount", type=int, default=3)
    parser.add_argument("--text", default="")
    parser.add_argument("--combo", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--audit", default="runs/desktop.log")
    args = parser.parse_args(argv)

    audit = Audit(args.audit)

    if args.action == "shot":
        result = screenshot(args.out, all_screens=args.all_screens,
                            dry_run=args.dry_run)
        detail = f"out={args.out}"
    elif args.action == "windows":
        result = list_windows(dry_run=args.dry_run)
        detail = "list"
    elif args.action == "size":
        result = Action(True, "屏幕尺寸", list(screen_size()))
        detail = "size"
    elif args.action == "focus":
        result = focus(args.title, dry_run=args.dry_run)
        detail = f"title={args.title}"
    elif args.action == "move":
        result = move(args.x, args.y, dry_run=args.dry_run)
        detail = f"({args.x},{args.y})"
    elif args.action == "click":
        result = click(args.x or None, args.y or None, args.button,
                       args.count, dry_run=args.dry_run)
        detail = f"({args.x},{args.y}) {args.button}x{args.count}"
    elif args.action == "drag":
        result = drag(args.x, args.y, args.x2, args.y2,
                      dry_run=args.dry_run)
        detail = f"({args.x},{args.y})->({args.x2},{args.y2})"
    elif args.action == "scroll":
        result = scroll(args.amount, dry_run=args.dry_run)
        detail = f"amount={args.amount}"
    elif args.action == "type":
        from .desktop import type_text

        result = type_text(args.text, dry_run=args.dry_run)
        detail = f"text={args.text[:40]!r}"
    else:  # key
        result = key(args.combo, dry_run=args.dry_run)
        detail = f"combo={args.combo}"

    audit.write(args.action, f"{detail} ok={result.ok} {result.detail}")
    print(json.dumps({"ok": result.ok, "detail": result.detail,
                      "data": result.data}, ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
