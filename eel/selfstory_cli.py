"""自画像命令行：看当前自画像，或从现有记忆重写一版。

```bash
python -m eel.selfstory_cli show
python -m eel.selfstory_cli refresh     # 调模型重写（需要 API key）
```
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from .selfstory import StoryStore, update


def _load_memories(root: Path) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(root.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("superseded_by"):
                continue
            rows.append(record)
    return rows


def _load_lore(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.selfstory_cli")
    parser.add_argument("action", choices=("show", "refresh"))
    parser.add_argument("--path", default="runs/qq-bot/self.json")
    parser.add_argument("--memory", default="runs/qq-bot/memory")
    parser.add_argument("--lore", default="runs/qq-bot/lore/global.jsonl")
    args = parser.parse_args(argv)

    store = StoryStore(Path(args.path))
    if args.action == "show":
        story = store.load()
        if not story.story:
            print("还没有自画像（用 refresh 生成）")
            return 0
        print(json.dumps(story.to_dict(), ensure_ascii=False, indent=2))
        print("\n--- 注入时的样子 ---")
        print(story.render())
        return 0

    from integrations.deepseek import make_caller

    memories = _load_memories(Path(args.memory))
    lore = _load_lore(Path(args.lore))
    story = update(store, memories, lore, make_caller(), reason="命令行重写")
    print(f"v{story.version} 已更新（材料 {len(memories)} 条记忆 / "
          f"{len(lore)} 条设定）")
    print(story.render())
    return 0


if __name__ == "__main__":
    sys.exit(main())
