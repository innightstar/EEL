"""复用账本：复用是被测出来的，不是被声明的。

出发点：让一次任务产生的资产与本次任务**解耦**，能在别的任务上复用。

但"可复用"不能写在资产里，只能从证据里读。这本账做的就是这件事：

- 每条资产记 `origin`（它从哪个任务类来）
- 只有**后置条件成立**的执行才算"验证通过"（工具报 ok 不算）
- 验证过的任务类减去 origin，就是**跨类复用证据**

三条由此推出的结论：

1. **探索段的执行不能算复用证据。** 探索不挂 asset_id，它只证明"模型这次做对了"，
   不证明"这条资产能复用"。所以复用证据只能靠主动在新任务类上评估来积累。
2. **复用次数不能进绩效函数。** 一旦它变成优化目标，变异器会学会把资产写得更模糊
   ——模糊的匹配更多任务、被用得更多、看起来更有价值。这是 popularity bias 在资产层的翻版，
   而且它正好会毁掉解耦本身。
3. **单一类的资产不是缺陷，未知才是。** 一条只在 origin 类验证过的资产可以完全正确，
   问题是不能把它当"可复用"来用。账本的作用是让这件事可见，而不是惩罚它。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import Asset, AssetSet
from .runner import RunResult


@dataclass
class ReuseRecord:
    asset_id: str
    origin_class: str | None
    validated_on: set[str] = field(default_factory=set)
    executions: int = 0
    validations: int = 0

    @property
    def transfer(self) -> set[str]:
        """跨类复用证据：验证过的类里，排除它的出生类。"""
        if self.origin_class is None:
            return set(self.validated_on)
        return set(self.validated_on) - {self.origin_class}

    @property
    def verdict(self) -> str:
        if not self.validated_on:
            return "unvalidated"      # 从未通过后置条件验证
        if self.transfer:
            return "cross-context"    # 已在出生类之外验证过
        return "single-context"       # 只在出生类验证过


def _produced_handles(
    asset: Asset, assets: AssetSet | None = None, seen: set[str] | None = None
) -> set[str]:
    """这条资产（含路线子树）会产出的句柄。"""
    produced = set(asset.writes)
    if assets is None or asset.kind.value != "route":
        return produced
    seen = seen or set()
    if asset.id in seen:
        return produced
    seen.add(asset.id)
    for child in asset.children:
        if child in assets:
            produced |= _produced_handles(assets[child], assets, seen)
    return produced


def missing_handles(
    asset: Asset,
    state: dict[str, Any],
    assets: AssetSet | None = None,
) -> list[str]:
    """绑不上的句柄：目标环境不提供这条资产需要的状态。

    这是"状态句柄耦合"的直接检测——比事后发现资产在新环境里行为诡异便宜得多。

    注意区分两类句柄：
    - `reads` 和 `expects` 里**不由自己产出**的部分 = 需要环境提供的（契约）
    - 自己（路线含子树）在 `writes` 里产出的部分 = 后置条件承诺的（不是需求）
    """
    produced = _produced_handles(asset, assets)
    needed = list(asset.reads) + [h for h in asset.expects if h not in produced]
    missing: list[str] = []
    for handle in needed:
        root = handle.split(".")[0]
        if root not in state and handle not in missing:
            missing.append(handle)
    return missing


def bindable(asset: Asset, state: dict[str, Any], assets: AssetSet | None = None) -> bool:
    return not missing_handles(asset, state, assets)


def reuse_ledger(assets: AssetSet, results: Iterable[RunResult]) -> dict[str, ReuseRecord]:
    ledger: dict[str, ReuseRecord] = {}
    for asset in assets.internal():
        ledger[asset.id] = ReuseRecord(
            asset_id=asset.id,
            origin_class=asset.origin.get("task_class"),
        )
    for res in results:
        for aid in res.used_assets:
            rec = ledger.get(aid)
            if rec is not None:
                rec.executions += 1
        for aid in res.validated:
            rec = ledger.get(aid)
            if rec is not None:
                rec.validations += 1
                rec.validated_on.add(res.task_class)
    return ledger


def transferable(assets: AssetSet, results: Iterable[RunResult]) -> list[str]:
    """已证明可跨类复用的资产。这份名单才是"解耦成功"的实证。"""
    ledger = reuse_ledger(assets, results)
    return sorted(aid for aid, rec in ledger.items() if rec.verdict == "cross-context")


def single_context(assets: AssetSet, results: Iterable[RunResult]) -> list[str]:
    ledger = reuse_ledger(assets, results)
    return sorted(aid for aid, rec in ledger.items() if rec.verdict == "single-context")


def binding_report(assets: AssetSet, state: dict[str, Any]) -> dict[str, list[str]]:
    """把资产集绑到某个目标环境上：哪些绑不上、缺什么句柄。

    这份报告是"这个仓库/这个项目能用多少现有资产"的直接答案。
    """
    out: dict[str, list[str]] = {}
    for asset in assets.internal():
        missing = missing_handles(asset, state, assets)
        if missing:
            out[asset.id] = missing
    return out


def describe(ledger: dict[str, ReuseRecord]) -> str:
    lines = []
    for aid in sorted(ledger):
        rec = ledger[aid]
        on = ",".join(sorted(rec.validated_on)) or "-"
        origin = rec.origin_class or "?"
        lines.append(
            f"{aid:32s} origin={origin:14s} validated_on={on:28s} "
            f"transfer={len(rec.transfer)} → {rec.verdict}"
        )
    return "\n".join(lines)
