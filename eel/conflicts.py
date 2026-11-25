"""知识层的失效检测：过期与竞争性预测。

内部资产有冷路径、有消融、有后置条件，失效会被"响亮地"发现。
**泛用知识没有这些机制**——它的失效是静默的：一条过期的知识会被正常检索、
正常注入，然后把 agent 引向一个已经不成立的前提。所以这一层必须靠外部检查。

两类检查，精度不同，处置也不同：

- **过期（stale）**：可由来源精确判定，可自动处理（标记 + 降权 + 重建）。
  - `source_missing`   来源资产已不存在
  - `version_drift`    来源资产改版了，知识还停在旧版
  - `expectation_drift` 来源资产的承诺变了，知识还停在旧承诺——最危险的一种，
    因为它看起来完全有效
- **竞争性预测（competing）**：两条知识在同一适用条件下对同一句柄给出不同预测。
  无法自动裁决，只能提交人工确认。**为什么无法自动裁决**：蒸馏记录丢掉了
  "这条主张发生在哪个决策点、在什么之后"的上下文，于是"两条互斥主张"和
  "两个先后步骤"在文本上不可区分。这是蒸馏的已知信息损失，也是它必须在
  人工确认队列里出现的原因。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .model import Asset, AssetKind, AssetSet


_DERIVED_RE = re.compile(r"^(?P<asset_id>.+)@v(?P<version>\d+)$")


def parse_derived_from(value: str | None) -> tuple[str, int] | None:
    """'flow.install@v3' → ('flow.install', 3)"""
    if not value:
        return None
    m = _DERIVED_RE.match(value)
    if not m:
        return None
    return m.group("asset_id"), int(m.group("version"))


@dataclass
class StaleFinding:
    knowledge_id: str
    reason: str          # source_missing / version_drift / expectation_drift
    detail: str

    def describe(self) -> str:
        return f"{self.knowledge_id}: {self.reason} — {self.detail}"


@dataclass
class CompetingFinding:
    a: str
    b: str
    handle: str
    value_a: object
    value_b: object

    def describe(self) -> str:
        return (
            f"{self.a} 与 {self.b} 在句柄 {self.handle!r} 上给出不同预测 "
            f"({self.value_a!r} vs {self.value_b!r}) — 需人工确认"
        )


def stale_knowledge(
    knowledge: Iterable[Asset],
    assets: AssetSet,
) -> list[StaleFinding]:
    findings: list[StaleFinding] = []
    for k in knowledge:
        if k.kind is not AssetKind.KNOWLEDGE:
            continue
        parsed = parse_derived_from(k.origin.get("derived_from"))
        if parsed is None:
            findings.append(
                StaleFinding(k.id, "source_missing", "origin.derived_from 缺失或格式不对，无法追溯来源")
            )
            continue
        asset_id, version = parsed
        if asset_id not in assets:
            findings.append(
                StaleFinding(k.id, "source_missing", f"来源资产 {asset_id} 已不存在")
            )
            continue
        source = assets[asset_id]
        if source.version != version:
            findings.append(
                StaleFinding(
                    k.id,
                    "version_drift",
                    f"来源已到 v{source.version}，知识停在 v{version}",
                )
            )
        if source.expects and source.expects != k.expects:
            findings.append(
                StaleFinding(
                    k.id,
                    "expectation_drift",
                    f"来源承诺变为 {source.expects!r}，知识仍记 {k.expects!r}",
                )
            )
    return findings


def _entry_key(asset: Asset) -> frozenset[str]:
    return frozenset(asset.entry.all_of) | frozenset(f"any:{e}" for e in asset.entry.any_of)


def _source_handles(asset: Asset, assets: AssetSet) -> tuple[set[str], set[str]]:
    """来源资产的读写句柄。知识记录本身不带这些，避免污染结构图。"""
    parsed = parse_derived_from(asset.origin.get("derived_from"))
    if parsed is None or parsed[0] not in assets:
        return set(), set()
    source = assets[parsed[0]]
    return set(source.reads), set(source.writes)


def competing_predictions(
    knowledge: Iterable[Asset],
    assets: AssetSet,
) -> list[CompetingFinding]:
    """同一适用条件 + 同一句柄 + 不同预测 + 互不消费对方的输出。

    最后那个条件是用来排除"先后步骤"的：如果 B 读 A 写的句柄，它们是流水线，
    不是互斥主张。
    """
    ks = [k for k in knowledge if k.kind is AssetKind.KNOWLEDGE]
    findings: list[CompetingFinding] = []
    for i, a in enumerate(ks):
        for b in ks[i + 1:]:
            if _entry_key(a) != _entry_key(b):
                continue
            a_reads, _ = _source_handles(a, assets)
            b_reads, _ = _source_handles(b, assets)
            for handle, va in a.expects.items():
                if handle not in b.expects:
                    continue
                vb = b.expects[handle]
                if va == vb:
                    continue
                if handle in a_reads or handle in b_reads:
                    continue  # 先后步骤，不是互斥主张
                findings.append(CompetingFinding(a.id, b.id, handle, va, vb))
    return findings


@dataclass
class ConflictReport:
    stale: list[StaleFinding]
    competing: list[CompetingFinding]

    @property
    def stale_ids(self) -> set[str]:
        return {f.knowledge_id for f in self.stale}

    def describe(self) -> str:
        lines = []
        for f in self.stale:
            lines.append("[stale]     " + f.describe())
        for f in self.competing:
            lines.append("[competing] " + f.describe())
        return "\n".join(lines) if lines else "no conflicts"


def check(knowledge: Iterable[Asset], assets: AssetSet) -> ConflictReport:
    ks = list(knowledge)
    return ConflictReport(
        stale=stale_knowledge(ks, assets),
        competing=competing_predictions(ks, assets),
    )


def review_queue(report: ConflictReport) -> list[str]:
    """需要人看的队列：当前只有竞争性预测进队列。

    过期可以自动处理（标记 + 重建），不占用人的注意力——人的注意力应该只花在
    机器无法裁决的事情上。
    """
    return [f.describe() for f in report.competing]
