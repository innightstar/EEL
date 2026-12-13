import io
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
ROOT = Path("runs")

print("=== 10053 出现次数 ===")
text = (ROOT / "bot.err.log").read_text(encoding="utf-8", errors="replace")
print(text.count("10053"))

print("\n=== 异常类型统计 ===")
types = Counter(re.findall(r"(\w+(?:Error|Exception))", text))
for name, count in types.most_common(8):
    print(f"  {name}: {count}")

print("\n=== 哨兵 stderr ===")
for i in (1, 2, 3):
    path = ROOT / f"sentinel-s{i}.err.log"
    if path.exists():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        print(f"  s{i}: {len(lines)} 行")
        for line in lines[-3:]:
            print("      " + line.strip()[:140])

print("\n=== QQ 在线状态 ===")
token = "2qYwFR-4aSrL9ZcGhDdsnX5u"
try:
    req = urllib.request.Request("http://127.0.0.1:3000/get_status",
                                 headers={"authorization": f"Bearer {token}"})
    import json

    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode())
    print(json.dumps(data.get("data"), ensure_ascii=False))
except Exception as exc:
    print("NapCat 未就绪:", type(exc).__name__, exc)
