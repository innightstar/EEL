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


def fetch_page(page: int, page_size: int, timeout: float = 20.0) -> tuple[list[dict], int]:
    query = urllib.parse.urlencode({"page": page, "pageSize": page_size})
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
    ap.add_argument("--out", default="data/skillhub/skills.jsonl")
    args = ap.parse_args()

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)

    total = 0
    seen: set[str] = set()
    rows: list[SkillRecord] = []
    with out.open("w", encoding="utf-8") as fh:
        for page in range(1, args.pages + 1):
            try:
                skills, total = fetch_page(page, args.page_size)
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
            print(f"[page {page}] +{len(skills)} 累计唯一 {len(seen)} / 全站 {total}")
            time.sleep(args.sleep)

    print()
    print(corpus_stats(rows, total).describe())
    print(f"-> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
