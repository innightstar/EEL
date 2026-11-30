"""扫 asar 里的 HTTP 路由与鉴权头名，产出接口清单。

一次性调查脚本：DSH 是 asar 打包的，源码读不到，但字符串在里面。
"""

import collections
import json
import re
from pathlib import Path

ASAR = Path(r"D:\DeepseekHarness\resources\app.asar")
OUT = Path(__file__).resolve().parent.parent / "reports" / "dsh-interface.json"


def main() -> None:
    text = ASAR.read_bytes().decode("utf-8", "ignore")

    quoted = re.findall(r'["\'`](/api/[A-Za-z0-9\-_/{}.]{2,48})["\'`]', text)
    routes = collections.Counter(
        q for q in quoted
        if not re.search(r"\.(js|ts|md|html|json|cjs|mjs|lazy)$", q)
    )

    ws = collections.Counter(
        m.group(0) for m in re.finditer(r'["\'`](/ws[A-Za-z0-9\-_/]{0,24})["\'`]', text)
    )

    headers = collections.Counter(
        m.group(0).lower()
        for m in re.finditer(r"x-dsh-[a-z\-]{2,24}|x-deepseek-[a-z\-]{2,24}", text, re.I)
    )

    auth = collections.Counter(
        m.group(0).lower()
        for m in re.finditer(r'"authorization"|\'authorization\'|"bearer "|\'bearer \'',
                             text, re.I)
    )

    payload = {
        "api_routes": [{"route": r, "count": n} for r, n in routes.most_common(60)],
        "websocket": [{"route": r, "count": n} for r, n in ws.most_common(20)],
        "headers": [{"name": h, "count": n} for h, n in headers.most_common(20)],
        "auth": [{"token": a, "count": n} for a, n in auth.most_common(10)],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")

    print(f"distinct quoted routes: {len(routes)}")
    for r, n in routes.most_common(30):
        print(f"  {n:5d}  {r}")
    print("\nwebsocket:")
    for r, n in ws.most_common(10):
        print(f"  {n:5d}  {r}")
    print("\nheaders:", [h for h, _ in headers.most_common(10)])
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()
