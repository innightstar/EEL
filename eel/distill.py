"""蒸馏：把内部资产定期"导出"成泛用知识。

方向决定（比 §2.4 原来的设想更重要）：

- **内部资产不追求泛化。** 它天生就是对某一类任务的优化，泛化会拿精度换射程。
- **跨任务复用走"软"的那条路**：把资产的洞察周期性地蒸馏进泛用知识库。

于是两个层次各司其职：内部资产负责精度，泛用知识负责射程。

三条铁律：

1. **蒸馏是导出，不是改写。** 知识记录由结构化字段派生（`entry` → 适用条件，
   `expects` → 可校验预测，`origin` → provenance），不让模型自由总结。
   资产是验证过的；蒸馏出来的话没人验证过，而且更软、更难被证伪——
   自由总结那一步正是失真进入的入口。
2. **带上反例。** 最值钱的出口不是"这条路线有效"，而是"这几类情况必须区分，
   混为一谈会白走一步"。反例来自 trace 里的 `deviation`。
3. **继承耐久性标签。** 源资产是 `model_patch`，蒸馏出的知识就带短 TTL；
   否则模型怪癖会通过知识库永久存活——这是"冻结模型怪癖"换一层发生。
"""

from __future__ import annotations

import copy
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import Asset, AssetKind, AssetSet, Durability, Rationale
from .reuse import ReuseRecord
from .trace import TraceRecord


@dataclass
class Distillation:
    knowledge: Asset
    derived_from: str
    reasons: list[str] = field(default_factory=list)


def _slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", text).strip("-")


def _claim_from_fields(asset: Asset, validated_on: Iterable[str]) -> str:
    """由结构化字段拼出 claim —— 不引入新信息，因此不会失真。"""
    import assertlang

    classes = ", ".join(sorted(validated_on)) or "（未跨类验证）"
    cond = " 且 ".join(asset.entry.all_of) if asset.entry.all_of else "无需额外前提"
    # expects 有三种合法写法（dict / list / 复合），统一交给断言语言来描述。
    # 这里原本写 `asset.expects.items()`，换成 list 写法就直接崩了。
    promise = (assertlang.describe(assertlang.parse(asset.expects))
               if asset.expects else "（无后置条件）")
    return f"在 {classes} 类任务上：当 {cond} 成立时，执行 {asset.id} 可达成 {promise}"


def distill_one(
    asset: Asset,
    validated_on: Iterable[str],
    counterexamples: list[str] | None = None,
    commit: str = "dev",
) -> Distillation:
    classes = set(validated_on)
    counterexamples = counterexamples or []

    notes_parts: list[str] = []
    if counterexamples:
        notes_parts.append("反例：" + "；".join(counterexamples[:3]) + "。")
    notes_parts.append("内部资产负责精度，本记录负责射程：不带可执行绑定，不可消融。")
    if asset.durability is Durability.MODEL_PATCH:
        notes_parts.append("耐久性=model_patch：模型升级后需要重新确认。")

    knowledge = Asset(
        id=f"knowledge.{_slug(asset.id)}",
        kind=AssetKind.KNOWLEDGE,
        entry=asset.entry,                 # 适用条件（同一套谓词 DSL）
        why=Rationale(
            claim=_claim_from_fields(asset, classes),
            evidence=[f"source:{asset.id}@v{asset.version}"],
            hypothesis=asset.why.hypothesis,
        ),
        action=None,                       # 知识没有可执行绑定
        # Q 从"后置条件"降级为"可校验预测"。这里必须原样搬运，不能 dict()：
        # expects 现在有 dict / list / 复合三种合法写法。
        expects=copy.deepcopy(asset.expects),
        origin={
            "derived_from": f"{asset.id}@v{asset.version}",
            "commit": commit,
            "validated_on": ",".join(sorted(classes)),
        },
        durability=asset.durability,       # 继承 TTL 类别
        notes=" ".join(notes_parts),
    )
    reasons = []
    if len(classes - {asset.origin.get("task_class")}) > 0:
        reasons.append("跨类已验证")
    if counterexamples:
        reasons.append("有误进/违约反例")
    return Distillation(knowledge=knowledge, derived_from=knowledge.origin["derived_from"], reasons=reasons)


def candidates(
    assets: AssetSet,
    ledger: dict[str, ReuseRecord],
    records: Iterable[TraceRecord] = (),
) -> list[tuple[str, str]]:
    """该蒸馏谁，按价值排序。

    优先：① 跨类已验证（射程已被证明）② 有误进/违约反例（区分信息最值钱）。
    第三类"即将退役的资产"由调用方补：它进冷路径前是最后一次提取洞察的机会。
    """
    deviations = Counter(
        rec.asset_id for rec in records if rec.deviation and rec.asset_id
    )
    out: list[tuple[str, str]] = []
    for aid, rec in ledger.items():
        if aid not in assets:
            continue
        if assets[aid].kind is AssetKind.KNOWLEDGE:
            continue
        reasons: list[str] = []
        if rec.transfer:
            reasons.append(f"跨类已验证 {sorted(rec.transfer)}")
        if deviations.get(aid):
            reasons.append(f"误进/违约 {deviations[aid]} 次")
        if reasons:
            out.append((aid, "；".join(reasons)))
    out.sort(key=lambda item: (0 if "跨类" in item[1] else 1, item[0]))
    return out


def distill(
    assets: AssetSet,
    ledger: dict[str, ReuseRecord],
    records: Iterable[TraceRecord] = (),
    commit: str = "dev",
    only: Iterable[str] | None = None,
) -> list[Distillation]:
    records = list(records)
    deviations = Counter(rec.asset_id for rec in records if rec.deviation and rec.asset_id)
    picked = [aid for aid, _ in candidates(assets, ledger, records)]
    if only is not None:
        wanted = set(only)
        picked = [aid for aid in picked if aid in wanted]

    drafts: list[Distillation] = []
    for aid in picked:
        rec = ledger[aid]
        counterexamples = []
        if deviations.get(aid):
            counterexamples.append(f"{aid} 在不适用的任务上被采用 {deviations[aid]} 次")
        drafts.append(
            distill_one(
                assets[aid],
                validated_on=rec.validated_on or {assets[aid].origin.get("task_class", "unknown")},
                counterexamples=counterexamples,
                commit=commit,
            )
        )
    return drafts


def fingerprint(asset: Asset) -> str:
    """知识记录的内容指纹，用于发现"蒸馏结果变了"（源资产改过）。"""
    raw = f"{asset.id}|{asset.why.claim}|{sorted(asset.expects.items())}|{asset.origin}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
