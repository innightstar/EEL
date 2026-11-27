"""采集 SkillHub 技能目录（需要本机联网；只读、只写本地 JSONL）。

用法：
    python scripts/fetch_skillhub.py --pages 20 --page-size 50 --out data/skillhub/skills.jsonl

设计约束：
- **只调 `GET /api/skills`**，不带任何写操作，不执行、不安装任何技能。
- **不读 `score`**（它是批次内相对值，见 docs/skillhub-api.md），落盘的只有稳定字段。
- 每页之间 sleep，避免把别人家接口打满。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.skillhub import SkillRecord, corpus_stats, from_api_record  # noqa: E402


API = "https://api.skillhub.cn/api/skills"
UA = "eel-replica/0.1 (skill catalog probe; contact: local)"


def fetch_page(
    page: int, page_size: int, keyword: str = "", timeout: float = 20.0
) -> tuple[list[dict], int]:
    params = {"page": page, "pageSize": page_size}
    if keyword:
        # 实测：只有 `keyword` 生效；q / search / kw / query / name / term 全被忽略
        params["keyword"] = keyword
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") != 0:
        raise RuntimeError(f"API 非成功码：{payload.get('code')} {payload.get('message')}")
    body = payload.get("data") or {}
    return body.get("skills") or [], int(body.get("total", 0) or 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=5)
    ap.add_argument("--page-size", type=int, default=50)
    ap.add_argument("--sleep", type=float, default=0.8)
    ap.add_argument("--keyword", default="")
    ap.add_argument(
        "--random-pages", type=int, default=0,
        help="随机翻页抽样。顺序翻页只代表默认排序，不是全站分布。",
    )
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/skillhub/skills.jsonl")
    args = ap.parse_args()

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)

    total = 0
    seen: set[str] = set()
    rows: list[SkillRecord] = []

    page_numbers: list[int]
    if args.random_pages > 0:
        _, total = fetch_page(1, args.page_size, args.keyword)
        max_page = max(1, total // max(args.page_size, 1))
        rng = random.Random(args.seed)
        page_numbers = sorted(rng.sample(range(1, max_page + 1),
                                         min(args.random_pages, max_page)))
    else:
        page_numbers = list(range(1, args.pages + 1))

    with out.open("w", encoding="utf-8") as fh:
        for step, page in enumerate(page_numbers, start=1):
            try:
                skills, total = fetch_page(page, args.page_size, args.keyword)
            except Exception as exc:  # 单页失败不该毁掉整次采集
                print(f"[page {page}] 失败：{exc}")
                continue
            for raw in skills:
                rec = from_api_record(raw)  # 注意：只取稳定字段，score 不进来
                if rec.slug in seen:
                    continue
                seen.add(rec.slug)
                rows.append(rec)
                fh.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
            print(f"[{step}/{len(page_numbers)} page={page}] +{len(skills)} "
                  f"累计唯一 {len(seen)} / 全站 {total}")
            time.sleep(args.sleep)

    print()
    print(corpus_stats(rows, total).describe())
    print(f"-> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
