"""语义召回评测：改写问法，看现有检索能不能找到。

评测集是手写的——问法故意避开记忆原文的关键词（同义改写），
测的才是"语义"而不是"字符串重合"。

```bash
python -m scripts.semantic_eval            # 基线（FTS + bigram）
python -m scripts.semantic_eval --expand   # 加 LLM 查询扩展
```
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

from eel.hippocampus import Hippocampus  # noqa: E402

# (scope, 改写后的问法, 期望命中的 key 子串)
CASES: list[tuple[str, str, str]] = [
    ("private-2651208410", "他希望你回话有多长", "回答长度控制规则"),
    ("private-2651208410", "他为什么要你像虚拟主播那样", "期望助手模拟独立人格"),
    ("private-2651208410", "网上查的东西会留下来教你吗", "无法通过搜索训练自己"),
    ("private-2651208410", "抓屏那个功能坏了是什么原因", "eel-desktop截图缺Pillow"),
    ("private-2651208410", "你现在靠什么记住以前说过的事", "记忆工具"),
    ("private-2651208410", "你是不是会编自己的经历", "不编造自己的生活与主张"),
    ("private-2651208410", "说话方式哪些地方可以改", "可调范围仅限表达风格"),
    ("group-263735866", "这儿的电费谁出", "电费由文杰承担"),
    ("group-263735866", "话说多长受什么控制", "精力值机制"),
    ("group-263735866", "文杰还有其他叫法吗", "文杰的别名"),
    ("group-263735866", "你在群里能不能点名别人", "助手无@人权限"),
    ("group-263735866", "你平时怎么称呼自己", "鲸的自我定位"),
]


def _expected_hit(hits, expect_substr: str) -> int:
    for index, hit in enumerate(hits, start=1):
        if expect_substr in str(hit.key) or expect_substr in str(hit.value):
            return index
    return 0


def evaluate(expander, vector: bool = False,
             hybrid: bool = False) -> dict:
    hc = Hippocampus(db_path=Path("runs/qq-bot/memory.db"),
                     memory_root=Path("runs/qq-bot/memory"))
    embedder = None
    if vector:
        from eel.embed import OnnxEmbedder, search as vector_search

        embedder = OnnxEmbedder()
        conn = hc._memory_db()
    given = 0
    ranks: list[int] = []
    rows = []
    for scope, query, expect in CASES:
        variants = [query]
        if expander is not None:
            try:
                variants += expander(query)
            except Exception as exc:
                print(f"  [扩展失败] {query}：{exc}")
        hits = []
        vec_hits = []
        if embedder is not None:
            from eel.hippocampus import Hit

            for row in vector_search(conn, embedder, query, scope=scope,
                                     limit=5):
                vec_hits.append(Hit(need=query, id=str(row["id"]),
                                    kind=str(row["kind"]),
                                    key=str(row["key"]),
                                    value=str(row["value"]),
                                    confidence=float(row["confidence"]),
                                    source="vec"))
        if hybrid:
            # RRF：向量排名与 FTS/bigram 排名融合
            fts_hits = hc.recall(scope, [query], limit=5).hits
            scores: dict[str, float] = {}
            objects: dict[str, object] = {}
            for rank, hit in enumerate(vec_hits, start=1):
                scores[hit.id] = scores.get(hit.id, 0) + 1 / (60 + rank)
                objects[hit.id] = hit
            for rank, hit in enumerate(fts_hits, start=1):
                scores[hit.id] = scores.get(hit.id, 0) + 1 / (60 + rank)
                objects.setdefault(hit.id, hit)
            ordered = sorted(scores, key=lambda ident: -scores[ident])
            hits = [objects[ident] for ident in ordered]
        else:
            hits = list(vec_hits)
            if embedder is None:
                for variant in variants:
                    result = hc.recall(scope, [variant], limit=5)
                    hits.extend(result.hits)
        # 去重
        seen, unique = set(), []
        for hit in hits:
            if hit.id in seen:
                continue
            seen.add(hit.id)
            unique.append(hit)
        rank = _expected_hit(unique, expect)
        if rank:
            given += 1
            ranks.append(rank)
        rows.append({"scope": scope, "query": query, "expect": expect,
                     "rank": rank, "variants": len(variants),
                     "top": [h.key for h in unique[:3]]})
        mark = f"rank {rank}" if rank else "MISS"
        print(f"  [{mark:>7}] {query}  → 期望：{expect}")
    total = len(CASES)
    hit5 = given / total
    mrr = sum(1.0 / rank for rank in ranks) / total if ranks else 0.0
    print(f"\n命中@5：{given}/{total} = {hit5:.1%}  MRR={mrr:.2f}")
    return {"total": total, "hit5": hit5, "mrr": mrr, "rows": rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expand", action="store_true")
    parser.add_argument("--vector", action="store_true")
    parser.add_argument("--hybrid", action="store_true")
    args = parser.parse_args()

    expander = None
    if args.expand:
        from eel.semantic import make_expander

        expander = make_expander()

    print("== 语义召回评测 ==")
    evaluate(expander, vector=args.vector, hybrid=args.hybrid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
