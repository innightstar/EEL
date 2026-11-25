"""跨运行的复用账本。

前面那个 `reuse_ledger` 只看得见一批 RunResult。真实系统里证据是跨会话、跨版本、
跨模型散落的，必须能归并，否则"可复用"永远只是当场结论。

三条设计决定：

1. **按 (asset_id, asset_version, task_class, model_version) 四元组建键。**
   少了版本键，资产一改版，旧证据会污染新判断；少了模型键，模型升级后新旧
   证据混在一起，而"资产集应随模型升级收缩"这个判断恰恰依赖模型维度。
2. **只记后置条件成立的验证。** 与 §13 的口径一致：工具报 ok 不算。
3. **旧版本证据不删除，但默认不参与当前判断。** 它们是"这条资产历史上被验证过"
   的证据，换版本后要重新积累——这与"跨版本贡献值不可比"是同一条原则。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .model import AssetSet
from .runner import RunResult


@dataclass(frozen=True)
class Cell:
    asset_id: str
    asset_version: int
    task_class: str
    model_version: str


class ReuseLedger:
    """可合并、可持久化的验证账本。"""

    def __init__(self) -> None:
        self.validated: dict[Cell, int] = {}

    # ---- 记录 ----

    def record(self, result: RunResult, assets: AssetSet) -> None:
        for asset_id in result.validated:
            asset = assets.assets.get(asset_id)
            if asset is None:
                continue
            cell = Cell(
                asset_id=asset_id,
                asset_version=asset.version,
                task_class=result.task_class,
                model_version=result.model_version,
            )
            self.validated[cell] = self.validated.get(cell, 0) + 1

    def extend(self, results: Iterable[RunResult], assets: AssetSet) -> "ReuseLedger":
        for result in results:
            self.record(result, assets)
        return self

    def merge(self, other: "ReuseLedger") -> "ReuseLedger":
        for cell, n in other.validated.items():
            self.validated[cell] = self.validated.get(cell, 0) + n
        return self

    # ---- 查询 ----

    def classes(
        self,
        asset_id: str,
        assets: AssetSet,
        model_version: str | None = None,
    ) -> list[str]:
        """当前版本（可选：指定模型版本）在哪些任务类上被验证过。"""
        asset = assets.assets.get(asset_id)
        if asset is None:
            return []
        out = {
            cell.task_class
            for cell in self.validated
            if cell.asset_id == asset_id
            and cell.asset_version == asset.version
            and (model_version is None or cell.model_version == model_version)
        }
        return sorted(out)

    def transfer(
        self,
        asset_id: str,
        assets: AssetSet,
        model_version: str | None = None,
    ) -> list[str]:
        """跨类复用证据：已验证的类减去出生类。"""
        asset = assets.assets.get(asset_id)
        if asset is None:
            return []
        origin = asset.origin.get("task_class")
        return [c for c in self.classes(asset_id, assets, model_version) if c != origin]

    def validated_on_any_version(self, asset_id: str) -> int:
        return sum(n for cell, n in self.validated.items() if cell.asset_id == asset_id)

    def stale_cells(self, assets: AssetSet) -> list[Cell]:
        """版本已过期的证据单元——不删，但应排除在当前判断之外。"""
        out: list[Cell] = []
        for cell in self.validated:
            asset = assets.assets.get(cell.asset_id)
            if asset is None or asset.version != cell.asset_version:
                out.append(cell)
        return sorted(out, key=lambda c: (c.asset_id, c.asset_version))

    def models(self) -> list[str]:
        return sorted({cell.model_version for cell in self.validated})

    def summary(self) -> dict[str, int]:
        return {
            "cells": len(self.validated),
            "validations": sum(self.validated.values()),
            "assets": len({c.asset_id for c in self.validated}),
        }

    # ---- 持久化 ----

    def to_dict(self) -> dict[str, Any]:
        return {
            "validated": [
                {
                    "asset_id": c.asset_id,
                    "asset_version": c.asset_version,
                    "task_class": c.task_class,
                    "model_version": c.model_version,
                    "n": n,
                }
                for c, n in sorted(
                    self.validated.items(),
                    key=lambda kv: (kv[0].asset_id, kv[0].asset_version,
                                    kv[0].task_class, kv[0].model_version),
                )
            ]
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ReuseLedger":
        ledger = cls()
        for row in raw.get("validated", []):
            cell = Cell(
                asset_id=row["asset_id"],
                asset_version=int(row["asset_version"]),
                task_class=row["task_class"],
                model_version=row["model_version"],
            )
            ledger.validated[cell] = ledger.validated.get(cell, 0) + int(row.get("n", 1))
        return ledger
