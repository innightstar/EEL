"""语义召回：用 LLM 把"需求"改写成多个检索词，再过现有检索。

## 为什么不是 embedding

- 本机没有 torch / onnxruntime，HF 直连被墙，hf-mirror 403
- PyPI 装 fastembed 时 SSL 抽风、Tsinghua 源无此包

## 为什么改写也有用

"他希望你回话有多长" 和记忆里的 "回答长度控制规则 / 最短回答"
字面一个词都不重合。**语义鸿沟可以用"改写"跨过去**：

```
需求 → LLM 改写成 3-5 个短词 → FTS/bigram 检索 → 合并去重
```

这比 embedding 弱（不能处理没见过的表达），但便宜、可解释、
且不依赖模型下载。等网络允许装 embedding 时可以换，接口不用改。
"""

from __future__ import annotations

import json
from typing import Any, Callable

EXPAND_PROMPT = """你在帮一个记忆检索系统改写查询。

用户的需求：{need}

请写出 3-5 个可能的检索关键词或短语：
- 覆盖同义说法、上位词、记忆里可能用的具体词
- 只写词或短语，不要解释，不要写句子
- 如果需求里有专名，保留专名

输出严格的 JSON 字符串数组：["…", "…", "…"]
"""


def parse_variants(raw: str, limit: int = 5) -> list[str]:
    text = raw or ""
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    variants: list[str] = []
    for item in data:
        word = str(item).strip().strip('"')
        if word and len(word) <= 40 and word not in variants:
            variants.append(word)
    return variants[:limit]


def make_expander(call: Callable[[str], str] | None = None
                  ) -> Callable[[str], list[str]]:
    """返回一个 expander(need) -> [variant...]，失败时返回空列表。"""
    if call is None:
        from integrations.deepseek import make_caller

        call = make_caller()

    def expand(need: str) -> list[str]:
        return parse_variants(call(EXPAND_PROMPT.format(need=need)))

    return expand


def semantic_recall(hippocampus: Any, scope: str, need: str,
                    expand: Callable[[str], list[str]], limit: int = 5):
    """改写后多路检索，合并去重。返回 Hippocampus recall 结果。"""
    variants = [need]
    try:
        variants += expand(need)
    except Exception:
        pass
    from .hippocampus import Hit, Recall

    merged = Recall()
    seen: set[str] = set()
    for variant in variants:
        result = hippocampus.recall(scope, [variant], limit=limit)
        for hit in result.hits:
            if hit.id in seen:
                continue
            seen.add(hit.id)
            merged.hits.append(Hit(need=need, id=hit.id, kind=hit.kind,
                                   key=hit.key, value=hit.value,
                                   confidence=hit.confidence,
                                   source=hit.source))
    if not merged.hits:
        merged.unmet = [need]
    return merged
