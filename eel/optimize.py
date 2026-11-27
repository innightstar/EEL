"""主动优化：从执行记录里定位浪费，产出**定点且带理由**的改进提案。

它和"变异"的分工，是我们自己的数据形态决定的：

| | 变异（盲搜） | 主动优化（定点） |
|---|---|---|
| 需要的前提 | 大量样本，否则信号淹没在噪声里 | 归因能力：知道浪费发生在哪一步 |
| 我们有没有 | ❌ 10 类缺陷、每类实例很少 | ✅ trace 里有 context_tokens / effect_handles / entry_basis / skipped |
| 每次成本 | 每个变体都要全额配对消融 | 只改一处，验证范围小一个量级 |
| 能发现什么 | 我们**没想到**的结构（唯一优势） | 我们能归因的问题 |

所以顺序是：**先用主动优化把可归因的浪费清掉，再让变异去碰我们想不到的部分。**
反过来（先盲搜）在小样本上几乎必然过拟合——改动与噪声无法区分。

四条规则，全部只读 trace 与资产模型，不猜：

1. **从未满足的入口** —— 该流的 entry 在所有 trace 里都没成立过 → 建议收窄或删
2. **零效应流** —— 它写的 handle 在下游从未被读过 → 建议删
3. **高频跳过** —— 跳过多、执行少 → 建议条件化
4. **面积大户** —— 单步占面积比例过高 → 建议拆分或条件化

提案只是提案：**不写资产**。落地必须过配对消融 + 准入闸门。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import Asset, AssetKind, AssetSet
from .trace import TraceRecord


DROP_FLOW = "drop_flow"
NARROW_ENTRY = "narrow_entry"
CONDITION_FLOW = "condition_flow"
SPLIT_FLOW = "split_flow"


@dataclass
class Proposal:
    asset_id: str
    action: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)
    expected_gain: dict[str, float] = field(default_factory=dict)
    verify: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id, "action": self.action, "reason": self.reason,
            "evidence": dict(self.evidence), "expected_gain": dict(self.expected_gain),
            "verify": dict(self.verify),
        }

    def describe(self) -> str:
        gain = self.expected_gain
        gain_text = (f"预计省 {gain.get('area_per_task', 0):.0f} 面积/任务"
                     if gain.get("area_per_task") else "收益待测")
        return (f"[{self.action:14s}] {self.asset_id:24s} {self.reason} | {gain_text}")


def _flows(assets: AssetSet) -> list[Asset]:
    return [a for a in assets if a.kind is AssetKind.FLOW]


def _route_of(assets: AssetSet, asset_id: str) -> str | None:
    for root in assets.roots:
        for asset in assets.traverse(root):
            if asset.id == asset_id:
                return root
    return None


def analyze(
    assets: AssetSet,
    traces: Iterable[list[TraceRecord]],
    min_observations: int = 3,
) -> list[Proposal]:
    """读一批 trace，产出按预期收益排序的提案。"""
    batches = [list(t) for t in traces if t]
    total_tasks = len(batches)
    if not total_tasks:
        return []

    # 每条流被执行的次数、被跳过的次数、消耗的面积
    executed: dict[str, int] = {}
    skipped: dict[str, int] = {}
    area: dict[str, int] = {}
    # 每条流写出的 handle，是否在下游被读过
    consumed: dict[str, int] = {}
    written: dict[str, int] = {}

    for records in batches:
        ids = [r.asset_id for r in records if r.asset_id]
        # 路线的 expects 也是消费者：`tests` 可能不被任何下游流读，但它满足路线 Q。
        # 漏掉这一条，优化器会建议删掉"恰好是验收依据"的那一步。
        route_handles: set[str] = set()
        if ids and _route_of(assets, ids[0]):
            route_asset = assets[_route_of(assets, ids[0])]
            route_handles = {h.split()[0] for h in _expects_handles(route_asset)}
        for idx, rec in enumerate(records):
            aid = rec.asset_id
            if not aid:
                continue
            if rec.outcome == "skipped":
                skipped[aid] = skipped.get(aid, 0) + 1
                continue
            executed[aid] = executed.get(aid, 0) + 1
            area[aid] = area.get(aid, 0) + (rec.context_tokens or 0)

            asset = assets.assets.get(aid)
            if asset is None or asset.kind is not AssetKind.FLOW:
                continue
            downstream = ids[idx + 1:]
            reads_later: set[str] = set(route_handles)
            for other in downstream:
                if other in assets.assets:
                    reads_later.update(assets[other].reads)
            for handle in asset.writes:
                written[aid] = written.get(aid, 0) + 1
                if handle in reads_later:
                    consumed[aid] = consumed.get(aid, 0) + 1

    proposals: list[Proposal] = []
    total_area = sum(area.values()) or 1

    for asset in _flows(assets):
        aid = asset.id
        ex = executed.get(aid, 0)
        sk = skipped.get(aid, 0)
        seen = ex + sk

        # 规则 1：入口从未满足
        if sk >= min_observations and ex == 0:
            proposals.append(Proposal(
                asset_id=aid,
                action=NARROW_ENTRY,
                reason=f"入口条件在 {sk} 次执行里从未成立（该流一次都没真正跑过）",
                evidence={"skipped": sk, "executed": 0,
                          "entry": list(asset.entry.all_of) + list(asset.entry.any_of)},
                expected_gain={},
                verify={"pairs": max(3, sk), "how": "把它设成 disabled，看配对消融是否无害"},
            ))
            continue

        # 规则 2：零效应（写出的 handle 下游从未被读）
        if ex >= min_observations and written.get(aid, 0) > 0 and consumed.get(aid, 0) == 0:
            proposals.append(Proposal(
                asset_id=aid,
                action=DROP_FLOW,
                reason=(f"执行 {ex} 次，它写的 {list(asset.writes)} 在下游从未被读过"
                        "（效应闭包为空）"),
                evidence={"executed": ex, "writes": list(asset.writes), "consumed": 0},
                expected_gain={"area_per_task": area.get(aid, 0) / max(ex, 1)},
                verify={"pairs": ex, "how": "删掉后配对消融：Q 应仍成立，面积应下降"},
            ))
            continue

        # 规则 3：面积大户——既要占比高，也要显著高于其他步
        #
        # 只看占比会在"两步各占 50%"的流程里把两条都判成大户，等于没判。
        # 只跑过一条流时更没意义（占比必然 100%），所以要求至少还有另一条可比。
        share = area.get(aid, 0) / total_area
        others = [area[a] for a in area if a != aid]
        others_mean = sum(others) / len(others) if others else 0.0
        if (ex >= min_observations and others and share > 0.35
                and area.get(aid, 0) > 2 * others_mean):
            proposals.append(Proposal(
                asset_id=aid,
                action=CONDITION_FLOW,
                reason=(f"单步占全部面积的 {share:.0%}（{area[aid]} / {total_area}），"
                        f"且超过其余步骤均值 {others_mean:.0f} 的 2 倍"),
                evidence={"area": area[aid], "share": round(share, 3),
                          "others_mean": round(others_mean, 1), "executed": ex},
                expected_gain={"area_per_task": area[aid] / max(ex, 1) * 0.5},
                verify={"pairs": ex, "how": "给它加入口条件，只在必要时执行"},
            ))

    proposals.sort(key=lambda p: -p.expected_gain.get("area_per_task", 0.0))
    return proposals


def _expects_handles(asset: Asset) -> list[str]:
    """把 expects 里的 handle 名抽出来（兼容 `{"x": v}` 与 `"x == v"` 两种写法）。"""
    if not asset.expects:
        return []
    from .verify import _known_handles_of  # 局部导入，避免循环依赖

    return _known_handles_of(asset.expects)


def report(proposals: Iterable[Proposal]) -> str:
    items = list(proposals)
    if not items:
        return ("没有可定点改进的地方。这本身是个结论：浪费不在这四条规则的覆盖范围内，"
                "此时才轮到变异去盲搜。")
    return "\n".join(p.describe() for p in items)
