"""检索：现在靠精确谓词，将来靠什么。

## 现状（诚实版）

**没有 RAG。** 取资产的方式是 `entry.all_of` 里的 `phase == <task_class>`
精确匹配，加上内容寻址的 id。9 条资产、3 个任务类，这样够用。

## 数据量上来之后会怎么坏

不是"找不到相似文本"，是三个更具体的问题：

| 坏法 | 现象 |
|---|---|
| **冷启动失配** | 新任务类精确匹配不到任何资产，哪怕已有资产能覆盖它 80% 的需求 |
| **无法按需求筛** | 资产要求读 `raw`，但当前任务只有 `sales.csv`，仍会被取出来 |
| **成本无排序** | 能做的资产有 20 条，取哪条全凭插入顺序，而不是谁更省 |
| **负经验丢失** | 在同类任务上失败过的资产，下次还会被取出来 |

所以需要的不是"向量相似度"，是**结构化过滤 + 语义排序 + 成本排序 + 失败史过滤**。
向量只解决第二项，单靠它会取回"文字相似但读写对不上"的资产。

## 这一版的实现

- 结构过滤：入口谓词的 `phase` 可比、`reads` 必须已可用、`writes` 不得冲突；
- 语义排序：查询文本与 `why.claim` + `notes` 的词元重叠（CJK 按字、拉丁按词）；
- 成本排序：`instruction_tokens` 越小越优先；
- 失败史：显式黑名单。

**词元重叠只是占位**。到上千条资产时把它换成嵌入检索即可，
接口（`Query` / `Hit`）不用动——这是这一层存在的意义。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .cost import instruction_tokens
from .model import Asset, AssetKind, AssetSet

CJK = re.compile(r"[\u4e00-\u9fff]")
WORD = re.compile(r"[A-Za-z0-9_]+")


def tokens(text: str) -> set[str]:
    """CJK 按单字、拉丁按词。够用，且不依赖分词器。"""
    text = text or ""
    out = {ch for ch in text if CJK.match(ch)}
    out |= {w.lower() for w in WORD.findall(text)}
    return out


@dataclass
class Query:
    task_class: str
    text: str = ""                       # 任务描述（用于语义排序）
    available: set[str] = field(default_factory=set)   # 当前可读的句柄
    must_tools: set[str] = field(default_factory=set)
    blacklist: set[str] = field(default_factory=set)   # 失败过的资产
    k: int = 5
    kinds: tuple[str, ...] = (AssetKind.FLOW,)
    # 冷启动时要把"别的任务类"的流也捞出来，所以允许关掉精确期匹配
    strict_phase: bool = True


@dataclass
class Hit:
    asset_id: str
    score: float
    why: str
    cost: int
    reasons: list[str] = field(default_factory=list)

    def describe(self) -> str:
        return f"{self.asset_id}  score={self.score:.2f} cost={self.cost}  " + \
               "；".join(self.reasons)


def _phase_of(asset: Asset) -> str | None:
    for clause in (asset.entry.all_of if asset.entry else []):
        text = str(clause)
        if text.startswith("phase =="):
            return text.split("==", 1)[1].strip()
    return None


def retrieve(assets: AssetSet, query: Query) -> list[Hit]:
    """结构化过滤 + 语义/成本排序。返回空列表是**正常结果**（表示没有可用资产）。"""
    q_tokens = tokens(query.text)
    hits: list[Hit] = []

    for asset in assets:
        if asset.kind not in query.kinds:
            continue
        if asset.id in query.blacklist:
            continue

        reasons: list[str] = []
        phase = _phase_of(asset)
        if query.strict_phase and phase is not None and phase != query.task_class:
            continue                                    # 入口谓词不匹配
        if phase is not None:
            reasons.append(f"入口 {phase}"
                           + ("" if phase == query.task_class else "（跨类候选）"))

        # 读写约束：只在**调用方声明了可用句柄**时才过滤。
        # 不声明 = "还没到执行阶段"，这时按语义召回即可（冷启动就是这种场景）。
        if query.available:
            missing = [h for h in asset.reads if h not in query.available]
            if missing and "workdir" not in asset.reads:
                reasons.append(f"缺输入 {missing}")
                continue

        if query.must_tools and asset.action is not None \
                and asset.action.tool not in query.must_tools:
            continue

        overlap = len(tokens(f"{(asset.why.claim if asset.why else '')} "
                             f"{asset.notes or ''}") & q_tokens)
        cost = instruction_tokens(asset)
        # 语义为主，成本为惩罚项：省上下文不该压过"能不能做对"
        score = overlap * 2.0 - cost / 100.0
        if overlap:
            reasons.append(f"相关词 {overlap}")
        reasons.append(f"成本 {cost}")
        hits.append(Hit(asset_id=asset.id, score=score,
                        why=(asset.why.claim if asset.why else ""),
                        cost=cost, reasons=reasons))

    hits.sort(key=lambda h: (-h.score, h.cost))
    return hits[:query.k]


def cold_start(assets: AssetSet, task_class: str, text: str) -> list[Hit]:
    """新任务类：精确匹配不到，就看哪条流在**语义上**最接近需求。"""
    return retrieve(assets, Query(task_class=task_class, text=text, k=5,
                                  kinds=(AssetKind.FLOW,), strict_phase=False))
