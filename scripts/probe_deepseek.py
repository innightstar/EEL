"""确认 DeepSeek API 能通：最小一次调用。

只打印模型名、token 数、耗时和回复片段——**不打印密钥**。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from integrations.deepseek import make_caller  # noqa: E402


def main() -> None:
    caller = make_caller()
    print(f"endpoint {caller.base_url}  model {caller.model}")
    print(f"key 长度 {len(caller.api_key)}")
    reply = caller("只回复两个字：在的")
    print(f"回复：{reply.strip()[:80]!r}")
    print(caller.stats.describe())


if __name__ == "__main__":
    main()
