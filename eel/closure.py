"""闭包：控制依赖 vs 数据依赖。

这是 §5.2 / R1 的那条补丁。

- call_closure  = 结构闭包（谁被它触发）
- effect_closure = 效应闭包（谁消费了它的输出）

**对 A 的消融，闭包要取效应闭包**，不是调用闭包。原因：调用树里"之后执行到的
点"未必是 A 的下游，但它可能读了 A 写的东西。消融 A 后它仍读旧值，差分是错的，
而且不报错。
"""

from __future__ import annotations

from collections import deque

from .graph import AFFECTS, INVOKES, AssetGraph


def _reach(graph: AssetGraph, start: str, kind: str) -> set[str]:
    seen: set[str] = set()
    queue: deque[str] = deque([start])
    while queue:
        cur = queue.popleft()
        for nxt in graph.out(cur, kind):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    seen.discard(start)
    return seen


def call_closure(graph: AssetGraph, start: str) -> set[str]:
    """结构闭包：删掉 start 会连带停掉哪些节点。"""
    return _reach(graph, start, INVOKES)


def effect_closure(graph: AssetGraph, start: str) -> set[str]:
    """效应闭包：哪些节点消费了 start 的输出（含间接消费）。"""
    return _reach(graph, start, AFFECTS)


def ablation_unit(graph: AssetGraph, asset_id: str) -> dict[str, set[str]]:
    """消融单元 = 被消融的资产 + 其效应闭包（+ 结构闭包，用于解释后果）。"""
    call = call_closure(graph, asset_id)
    effect = effect_closure(graph, asset_id)
    return {
        "asset": {asset_id},
        "call": call,
        "effect": effect,
        "union": {asset_id} | call | effect,
    }


def closure_gap_report(graph: AssetGraph, asset_id: str) -> str:
    """给单资产出一份"闭包差异"报告——调用闭包漏掉、效应闭包补上的节点。

    这些节点就是 R1 的受害者：删掉 asset_id 后它们会静默地读旧状态。
    """
    call = call_closure(graph, asset_id)
    effect = effect_closure(graph, asset_id)
    hidden = sorted(effect - call)
    if not hidden:
        return f"{asset_id}: effect closure == call closure, no hidden consumers"
    return (
        f"{asset_id}: {len(hidden)} consumer(s) invisible to call closure → "
        + ", ".join(hidden)
    )
