"""探测 SkillHub 的搜索参数名。

做法：拿一个明确存在的中文关键词，逐个候选参数名请求，比较返回结果是否
**真的被过滤**（判据：首条 slug 与不带参的基线不同，且多条命中关键词）。

不做假设——`q` 我实测过是被忽略的。
"""

import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

API = "https://api.skillhub.cn/api/skills"
UA = "eel-replica/0.1 (skill catalog probe)"
KEYWORD = "招投标"  # 样本里有大量这类技能，容易判断是否真的过滤


def get(params: dict, timeout: float = 15.0) -> dict:
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch(params: dict) -> tuple[list[dict], int]:
    data = get(params)
    body = data.get("data") or {}
    return body.get("skills") or [], int(body.get("total", 0) or 0)


def main() -> None:
    baseline, total = fetch({"pageSize": 5})
    base_slugs = [s.get("slug") for s in baseline]
    print(f"基线（无搜索参数）: total={total} 首条={base_slugs[0]}")

    candidates = ["q", "keyword", "search", "kw", "query", "name", "term"]
    hits: list[str] = []
    for param in candidates:
        try:
            skills, sub_total = fetch({"pageSize": 5, param: KEYWORD})
        except Exception as exc:
            print(f"  {param:8s} 请求失败：{type(exc).__name__} {exc}")
            continue
        slugs = [s.get("slug") for s in skills]
        filtered = slugs and slugs[0] != base_slugs[0]
        # 命中率：标题或描述里是否真的出现关键词
        matched = sum(
            1 for s in skills
            if KEYWORD in (s.get("name", "") + (s.get("description_zh") or ""))
        )
        flag = "★ 生效" if filtered else "  忽略"
        print(f"  {param:8s} {flag}  total={sub_total:>7d} 首条={slugs[0] if slugs else '-'} "
              f"含关键词={matched}/{len(skills)}")
        if filtered:
            hits.append(param)
        time.sleep(0.5)

    print()
    if hits:
        print(f"可用搜索参数: {hits}")
    else:
        print("候选参数全部无效——搜索可能走另一个端点（例如 /api/search）")


if __name__ == "__main__":
    main()
