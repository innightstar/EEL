"""图投影与引用完整性。

图不是权威源——它是流元模型的投影，可丢弃、可重建、可按 commit 快照。

两类边必须分开（§3.2）：
- invokes : 结构边（谁触发谁），与流元模型一一映射，事实性、硬约束。
- affects : 效应边（谁消费了谁的输出），由 effect_handles 派生，用于消融闭包。

混用两类边会让 graph RAG 退化成能自圆其说的胡话生成器。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .model import Asset, AssetKind, AssetSet


INVOKES = "invokes"
AFFECTS = "affects"


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    kind: str


@dataclass
class AssetGraph:
    nodes: set[str] = field(default_factory=set)
    edges: list[Edge] = field(default_factory=list)

    def out(self, asset_id: str, kind: str | None = None) -> list[str]:
        out: list[str] = []
        for e in self.edges:
            if e.src != asset_id:
                continue
            if kind is not None and e.kind != kind:
                continue
            if e.dst not in out:
                out.append(e.dst)
        return out

    def in_(self, asset_id: str, kind: str | None = None) -> list[str]:
        out: list[str] = []
        for e in self.edges:
            if e.dst != asset_id:
                continue
            if kind is not None and e.kind != kind:
                continue
            if e.src not in out:
                out.append(e.src)
        return out

    def edges_of(self, kind: str) -> list[Edge]:
        return [e for e in self.edges if e.kind == kind]

    def degree(self, asset_id: str, kind: str | None = None) -> int:
        return len(self.out(asset_id, kind)) + len(self.in_(asset_id, kind))


def build_graph(assets: AssetSet) -> AssetGraph:
    """投影：(1) children → invokes 边；(2) 同句柄的写→读 → affects 边。

    affects 是**全局**近似的：两个资产读写同一句柄，未必会在同一任务里共现。
    这是有意的过近似——宁可有冗余边，不可漏掉消费者（见 §5.2 R1）。
    """
    graph = AssetGraph(nodes=set(assets.assets))

    for asset in assets:
        for child in asset.children:
            graph.edges.append(Edge(src=asset.id, dst=child, kind=INVOKES))

    writers: dict[str, list[str]] = {}
    readers: dict[str, list[str]] = {}
    for asset in assets:
        for h in asset.writes:
            writers.setdefault(h, []).append(asset.id)
        for h in asset.reads:
            readers.setdefault(h, []).append(asset.id)

    for handle, w_ids in writers.items():
        for w in w_ids:
            for r in readers.get(handle, []):
                if r == w:
                    continue
                edge = Edge(src=w, dst=r, kind=AFFECTS)
                if edge not in graph.edges:
                    graph.edges.append(edge)

    return graph


def _declared_handles(assets: AssetSet, asset: Asset, seen: set[str] | None = None) -> set[str]:
    """一个资产声明过的句柄集合。

    ROUTE 自己不执行动作，它承诺的终态由子树产生，所以要把子树的句柄并进来
    ——否则每条路线都会因为"expects 里的 handle 不是自己写的"而报错。
    """
    seen = seen or set()
    if asset.id in seen:
        return set()
    seen.add(asset.id)
    handles = set(asset.reads) | set(asset.writes)
    if asset.kind is AssetKind.ROUTE:
        for child in asset.children:
            if child in assets:
                handles |= _declared_handles(assets, assets[child], seen)
    return handles


def integrity_report(assets: AssetSet) -> list[str]:
    """引用完整性：结构边端点必须存在。图腐化是静默的，所以要做成 CI 门禁。"""
    problems: list[str] = []
    for asset in assets:
        for child in asset.children:
            if child not in assets:
                problems.append(f"{asset.id}: dangling child {child!r}")
    for root in assets.roots:
        if root not in assets:
            problems.append(f"dangling root {root!r}")

    # 每个非根资产应至少被一个父节点引用，否则是孤儿（多半是重构残留）
    referenced: set[str] = set()
    for asset in assets:
        referenced.update(asset.children)
    for asset in assets:
        if asset.id not in referenced and asset.id not in assets.roots and asset.children:
            problems.append(f"{asset.id}: has children but is not a root and has no parent")

    # 句柄声明检查：流至少要声明读或写，否则效应闭包无从计算
    for asset in assets.internal():
        if asset.action and not asset.reads and not asset.writes:
            problems.append(
                f"{asset.id}: no effect_handles declared (reads/writes empty) — "
                "effect closure cannot see its consumers"
            )
        declared = _declared_handles(assets, asset)
        for handle in asset.expects:
            if handle not in declared:
                problems.append(
                    f"{asset.id}: expects handle {handle!r} not declared in reads/writes"
                )
    return problems


def advisories_report(assets: AssetSet) -> list[str]:
    """不是错误，但缺了会让资产无法被验证的项。

    这两条都直接削弱归因能力，所以应该像 lint 一样常驻可见：
    - 没有 why.claim → 决策没有可被推翻的假设，变异没有靶子
    - 没有 expects   → 工具假成功与真正成功在 trace 里长得一样
    """
    out: list[str] = []
    for asset in assets.internal():
        if asset.why.is_empty():
            out.append(f"{asset.id}: missing why.claim")
        if asset.kind is AssetKind.FLOW and not asset.expects and (asset.reads or asset.writes):
            out.append(f"{asset.id}: missing expects")
    return out


def orphan_assets(assets: AssetSet) -> list[str]:
    """结构孤儿：有子节点，但既不是根也没有任何父节点引用。

    这是真正的结构断裂（重构残留）。注意它和"未被任何路线引用"是两件事——
    后者是 unrouted，属于死资产候选，用 usage 统计判定，不算完整性错误。
    """
    referenced: set[str] = set()
    for asset in assets:
        referenced.update(asset.children)
    return [
        a.id
        for a in assets
        if a.children and a.id not in referenced and a.id not in assets.roots
    ]


def unrouted_assets(assets: AssetSet) -> list[str]:
    """从任何根（route）出发都不可达的内部资产。

    它们未必是死资产（可能是探索段会自发用到的流），但一定是"没挂上路线"的，
    该进死资产扫描的候选池。
    """
    seen: set[str] = set()
    stack: list[str] = list(assets.roots)
    while stack:
        cur = stack.pop()
        if cur in seen or cur not in assets:
            continue
        seen.add(cur)
        stack.extend(assets[cur].children)
    return sorted(a.id for a in assets.internal() if a.id not in seen)
