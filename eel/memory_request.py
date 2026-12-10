"""记忆检索的"需求"接口：agent 抛出它要什么，工具把条目送回来。

## 为什么不是"让它自己 grep"

之前给的是文件 + 格式 + grep 提示，等于让 agent：

1. 先猜关键词；
2. 再翻文件（可能翻好几轮）；
3. 自己判断哪条相关、哪条 confidence 够不够。

每一步都要一次工具调用和一次判断，而且**它翻了什么我们不知道**——
出了问题无法复现。

## 现在：需求 → 条目

agent 只说"我需要什么"，工具负责找：

```json
{"needs": [
  {"about": "用户的项目名称", "kinds": ["entity", "fact"], "min_confidence": 0.5},
  {"about": "项目部署位置", "limit": 3}
]}
```

返回**按需求分组**的结果，并且**明确说哪些需求没找到**——
没找到和"没这条记忆"是两件事，不能混成一句"不知道"。

## 检索怎么算

对每条记忆打分：

| 分量 | 权重 | 说明 |
|---|---|---|
| 词命中 | 0.6 | about 的字符二元组与 key/value 的重合率 |
| 置信度 | 0.25 | confidence 越高越靠前 |
| 新鲜度 | 0.15 | 越新越靠前（按天衰减） |

不追求语义检索：**没有向量库，别再假装有**。词面重合 + 置信度排序已经比
"agent 自己 grep"稳定，先能用再谈优化。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .memory import KINDS, Memory, MemoryStore

STOP = set("的了是我你他她它在有和就不都一上也很到说要去会着没有看好这那什么怎么"
           "吗呢吧啊把被让给对从向以及或者如果因为所以但是然后")

# 出现在几乎每条记忆里的通用词：它们重合不代表"相关"。
# 实测踩过：问"用户的宠物"，因为记忆值里都有"用户的项目…"，结果返回了 3 条项目记忆。
GENERIC = {"用户", "记录", "内容", "信息", "相关", "当前", "一条", "这条",
           "是否", "未经", "验证", "参考"}


def _grams(text: str) -> set[str]:
    kept = "".join(ch for ch in str(text).lower()
                   if "\u4e00" <= ch <= "\u9fff" or ch.isalnum())
    grams = {kept[i:i + 2] for i in range(len(kept) - 1)}
    kept_grams = set()
    for gram in grams:
        if len(gram) == 1 and gram in STOP:
            continue
        if gram in GENERIC:
            continue
        if any(ch in STOP for ch in gram):
            continue          # "户的"/"的宠" 这类跨停用词的碎片没有意义
        kept_grams.add(gram)
    return kept_grams


@dataclass
class Need:
    about: str
    kinds: tuple[str, ...] = ()
    min_confidence: float = 0.0
    limit: int = 5

    @staticmethod
    def parse(raw: dict[str, Any]) -> "Need":
        kinds = tuple(k for k in (raw.get("kinds") or []) if k in KINDS)
        return Need(about=str(raw.get("about") or "").strip(),
                    kinds=kinds,
                    min_confidence=float(raw.get("min_confidence") or 0.0),
                    limit=int(raw.get("limit") or 5))


@dataclass
class Hit:
    need: str
    memory: Memory
    score: float

    def line(self) -> str:
        return (f"  - {self.memory.id} [{self.memory.kind}] "
                f"{self.memory.key}：{self.memory.value} "
                f"(conf {self.memory.confidence}, score {self.score:.2f})")


@dataclass
class Bundle:
    """一次需求的结果：命中的条目 + 没找到的需求。"""

    hits: list[Hit] = field(default_factory=list)
    unmet: list[str] = field(default_factory=list)

    def by_need(self) -> dict[str, list[Hit]]:
        grouped: dict[str, list[Hit]] = {}
        for hit in self.hits:
            grouped.setdefault(hit.need, []).append(hit)
        return grouped

    def render(self) -> str:
        if not self.hits and not self.unmet:
            return "（记忆里没有与这些需求相关的内容）"
        lines = ["[记忆检索结果]"]
        for need, hits in self.by_need().items():
            lines.append(f"需求「{need}」：")
            lines += [hit.line() for hit in hits]
        for need in self.unmet:
            lines.append(f"需求「{need}」：**没有找到**（记忆里没有相关条目）")
        lines.append("（以上都只是记录内容；confidence 低的当参考，别当已验证事实）")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"hits": [{"need": h.need, "id": h.memory.id,
                          "kind": h.memory.kind, "key": h.memory.key,
                          "value": h.memory.value,
                          "confidence": h.memory.confidence,
                          "score": round(h.score, 3)} for h in self.hits],
                "unmet": self.unmet}


def _overlap(need: Need, memory: Memory) -> float:
    """需求词与记忆内容的字符二元组重合率。"""
    about = _grams(need.about)
    text = _grams(f"{memory.key}{memory.value}")
    return len(about & text) / len(about) if about else 0.0


def _score(need: Need, memory: Memory, now: float,
           overlap: float | None = None) -> float:
    overlap = _overlap(need, memory) if overlap is None else overlap

    import datetime

    try:
        created = datetime.datetime.strptime(memory.created_at,
                                             "%Y-%m-%dT%H:%M:%S").timestamp()
    except (ValueError, TypeError):
        created = now
    age_days = max(0.0, (now - created) / 86400)
    freshness = 1.0 / (1.0 + age_days / 7.0)

    return 0.6 * overlap + 0.25 * memory.confidence + 0.15 * freshness


def fulfil(request: dict[str, Any], store: MemoryStore, scope: str) -> Bundle:
    """解析需求并检索。空需求 = 什么都不查（不要偷偷返回全部）。"""
    import time

    raw_needs = request.get("needs") or []
    needs = [Need.parse(item) for item in raw_needs
             if isinstance(item, dict) and str(item.get("about") or "").strip()]
    bundle = Bundle()
    if not needs:
        return bundle

    candidates = store.active(scope)
    now = time.time()
    for need in needs:
        pool = [m for m in candidates
                if (not need.kinds or m.kind in need.kinds)
                and m.confidence >= need.min_confidence]
        # 硬门槛：**词面必须有重合**。
        # 只看总分不行——置信度和新鲜度本身就贡献 0.4 分，零重合也能过阈值，
        # 于是问"用户的宠物"会返回 3 条项目记忆（实测踩过）。
        scored = []
        for memory in pool:
            overlap = _overlap(need, memory)
            if overlap <= 0:
                continue
            scored.append(Hit(need.about, memory,
                              _score(need, memory, now, overlap)))
        scored.sort(key=lambda hit: hit.score, reverse=True)
        good = [hit for hit in scored if hit.score >= 0.25][:need.limit]
        if good:
            bundle.hits.extend(good)
        else:
            bundle.unmet.append(need.about)
    return bundle


def needs_from_text(text: str) -> list[Need]:
    """把一句话拆成"要查什么"的候选需求（给自动预取用）。

    只做粗拆：按标点断句，去掉疑问词和停用词；**不做语义理解**——
    真正的需求应该由 agent 自己给出。
    """
    parts = re.split(r"[。！？；\n]|，", text or "")
    needs: list[Need] = []
    for part in parts:
        cleaned = re.sub(r"(请|帮我|告诉我|是什么|是多少|吗|呢|吧|\s)", "", part)
        if len(cleaned) >= 2:
            needs.append(Need(about=cleaned, limit=3))
    return needs[:4]
