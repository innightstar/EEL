"""SkillHub API 记录的规范化与语料统计。

一条硬纪律：**丢掉落 `score`。**

`score` 是批次内相对值——同一个 skill 在 `pageSize=1/2/3/5` 下分别拿到
100000 / 100000 / 2034 / 2034（实测，见 docs/skillhub-api.md）。跨响应不可比，
因此它不能进入任何统计或评价。`STABLE_FIELDS` 是实测稳定的那批字段。

另一条：API **不提供产物契约**。它给的是目录元数据（名字、类目、下载量、
是否需要 api key），不给 `produces`。所以"能不能产出要求的产物"仍需人工标注
——这正是 `skillcard.produces` 必须由人填、并带证据等级的原因。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable


# 实测稳定的字段。score 刻意不在其中。
STABLE_FIELDS = (
    "slug", "name", "description", "description_zh", "category",
    "downloads", "stars", "installs", "version", "source",
    "verified", "created_at", "updated_at", "homepage",
)

# 明确不可用的字段（保留清单是为了让"为什么不用"可被查到）
UNSTABLE_FIELDS = ("score",)


class UnstableFieldUsed(ValueError):
    """当有人试图用 score 排序/比较时抛这个，而不是静默给出错误结论。"""


@dataclass
class SkillRecord:
    slug: str
    name: str
    category: str
    description_zh: str = ""
    downloads: int = 0
    stars: int = 0
    installs: int = 0
    version: str = ""
    source: str = ""
    requires_api_key: bool = False
    publisher_verified: bool = False
    skill_verified: bool = False
    updated_at: int = 0
    homepage: str = ""

    @property
    def self_contained(self) -> bool:
        """不需要外部凭据 = 可以被独立评价，而不必先拿到某个 key。"""
        return not self.requires_api_key

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug, "name": self.name, "category": self.category,
            "description_zh": self.description_zh, "downloads": self.downloads,
            "stars": self.stars, "installs": self.installs, "version": self.version,
            "source": self.source, "requires_api_key": self.requires_api_key,
            "publisher_verified": self.publisher_verified,
            "skill_verified": self.skill_verified,
            "updated_at": self.updated_at, "homepage": self.homepage,
        }


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() == "true"


def from_api_record(raw: dict[str, Any]) -> SkillRecord:
    """单条规范化。只读 STABLE_FIELDS 里存在的东西，`score` 一律不碰。"""
    labels = raw.get("labels") or {}
    publisher = raw.get("publisher") or {}
    return SkillRecord(
        slug=raw.get("slug", ""),
        name=raw.get("name", ""),
        category=raw.get("category", ""),
        description_zh=raw.get("description_zh") or raw.get("description") or "",
        downloads=int(raw.get("downloads", 0) or 0),
        stars=int(raw.get("stars", 0) or 0),
        installs=int(raw.get("installs", 0) or 0),
        version=str(raw.get("version", "")),
        source=raw.get("source", ""),
        requires_api_key=_as_bool(labels.get("requires_api_key")),
        publisher_verified=_as_bool(publisher.get("verified")),
        skill_verified=_as_bool(raw.get("verified")),
        updated_at=int(raw.get("updated_at", 0) or 0),
        homepage=raw.get("homepage", ""),
    )


def parse_page(payload: dict[str, Any] | str) -> tuple[list[SkillRecord], int]:
    """解析一页响应。返回 (记录, total)。`code != 0` 直接报错，不静默返回空。"""
    data = json.loads(payload) if isinstance(payload, str) else payload
    if data.get("code") != 0:
        raise ValueError(f"API 返回非成功码：{data.get('code')} {data.get('message')}")
    body = data.get("data") or {}
    records = [from_api_record(r) for r in body.get("skills") or []]
    return records, int(body.get("total", 0) or 0)


def rank_by(records: Iterable[SkillRecord], key: str) -> list[SkillRecord]:
    """按稳定字段排序。用 `score` 会抛错——因为这个排序没有意义。"""
    if key in UNSTABLE_FIELDS:
        raise UnstableFieldUsed(
            f"{key!r} 是批次内相对值，跨响应不可比，不能用于排序"
            f"（详见 docs/skillhub-api.md）"
        )
    if key not in STABLE_FIELDS:
        raise KeyError(f"未知排序字段 {key!r}")
    return sorted(records, key=lambda r: getattr(r, key, 0), reverse=True)


@dataclass
class CorpusStats:
    n: int = 0
    total: int = 0
    self_contained: int = 0
    requires_key: int = 0
    sources: dict[str, int] = field(default_factory=dict)
    categories: dict[str, int] = field(default_factory=dict)
    downloads_p50: int = 0
    downloads_p90: int = 0
    downloads_max: int = 0
    publisher_verified: int = 0

    @property
    def self_contained_ratio(self) -> float:
        return self.self_contained / self.n if self.n else 0.0

    def describe(self) -> str:
        parts = [
            f"样本={self.n} / 全站={self.total}",
            f"自包含={self.self_contained}（{self.self_contained_ratio:.0%}）",
            f"需 API key={self.requires_key}",
            f"下载 p50={self.downloads_p50} p90={self.downloads_p90} max={self.downloads_max}",
        ]
        if self.sources:
            parts.append("来源=" + " ".join(f"{k}:{v}" for k, v in sorted(self.sources.items())))
        if self.categories:
            top = sorted(self.categories.items(), key=lambda kv: -kv[1])[:5]
            parts.append("类目 top5=" + " ".join(f"{k}:{v}" for k, v in top))
        return " | ".join(parts)


def _quantile(values: list[int], q: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
    return ordered[idx]


def corpus_stats(records: Iterable[SkillRecord], total: int = 0) -> CorpusStats:
    rows = list(records)
    downloads = [r.downloads for r in rows]
    sources: dict[str, int] = {}
    categories: dict[str, int] = {}
    for r in rows:
        sources[r.source] = sources.get(r.source, 0) + 1
        categories[r.category] = categories.get(r.category, 0) + 1
    return CorpusStats(
        n=len(rows),
        total=total,
        self_contained=sum(1 for r in rows if r.self_contained),
        requires_key=sum(1 for r in rows if r.requires_api_key),
        sources=sources,
        categories=categories,
        downloads_p50=_quantile(downloads, 0.5),
        downloads_p90=_quantile(downloads, 0.9),
        downloads_max=max(downloads) if downloads else 0,
        publisher_verified=sum(1 for r in rows if r.publisher_verified),
    )


def load_jsonl(path) -> list[SkillRecord]:
    from pathlib import Path

    rows: list[SkillRecord] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(SkillRecord(**json.loads(line)))
    return rows
