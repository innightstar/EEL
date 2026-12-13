"""手动触发一次自主探索（用 ACP 会话，能真正上网查）。

```bash
python -m eel.explore_cli --topic "sqlite-vec 是什么" 
python -m eel.explore_cli --from-gaps      # 从缺口文件里挑
```
"""

from __future__ import annotations

import argparse
import io
import sys
import tempfile
from pathlib import Path

from .explore import Explorer, Topic, load_gaps, pick_topics
from .lorebook import Lorebook
from .memory import MemoryStore


def _ask_factory(patch: Path | None):
    from .acpclient import AcpServer

    server = AcpServer(init_timeout=120, patch=patch)
    session = server.new_session(tempfile.mkdtemp(prefix="explore-"))

    def ask(prompt: str) -> str:
        result = server.prompt(session, prompt, timeout=300)
        return result.text or ""

    return server, ask


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.explore_cli")
    parser.add_argument("--topic", default="")
    parser.add_argument("--from-gaps", action="store_true")
    parser.add_argument("--gaps", default="runs/gaps.jsonl")
    parser.add_argument("--memory", default="runs/qq-bot/memory")
    parser.add_argument("--lore", default="runs/qq-bot/lore/global.jsonl")
    parser.add_argument("--patch", default="specs/acp-image.patch.yml")
    parser.add_argument("--scope", default="self")
    args = parser.parse_args(argv)

    if args.topic:
        topic = Topic(text=args.topic, reason="手动指定", score=1.0)
    elif args.from_gaps:
        gaps = load_gaps(args.gaps)
        if not gaps:
            print("没有记录到缺口")
            return 0
        memory = MemoryStore(Path(args.memory))
        memories: list[dict] = []
        for path in sorted(Path(args.memory).glob("*.jsonl")):
            import json

            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        memories.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        picked = pick_topics(gaps, memories, limit=1)
        if not picked:
            print("没有可查的缺口")
            return 0
        topic = picked[0]
    else:
        parser.print_help()
        return 0

    patch = Path(args.patch) if args.patch else None
    print(f"研究：{topic.text}")
    server, ask = _ask_factory(patch)
    try:
        explorer = Explorer(ask=ask, memory=MemoryStore(Path(args.memory)),
                            lore=Lorebook(Path(args.lore)),
                            scope=args.scope)
        result = explorer.explore(topic, raw_dir="runs/explore-raw")
        print(f"\n学到 {result.learned} 条")
        for finding in result.findings:
            print(f"  [{finding['kind']}] {finding['key']}")
            print(f"      {finding['value'][:110]}")
            print(f"      来源：{finding['source_url']}")
        if result.summary:
            print(f"\n它自己的总结：{result.summary}")
        if result.gaps_left:
            print("还没查清：" + "；".join(result.gaps_left))
        if result.error:
            print(f"错误：{result.error}")
        if not result.findings:
            raws = sorted(Path("runs/explore-raw").glob("*.txt"))
            if raws:
                tail = raws[-1].read_text(encoding="utf-8")[-800:]
                print("\n原始输出末尾（解析失败时可查）：")
                print(tail)
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
