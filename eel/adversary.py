"""对抗校验：不从"它做对了吗"出发，而从"它会在哪儿错"出发。

契约校验（Q）回答"效应发生了没"；对抗校验回答**"你验证的东西对不对"**。
后者的产物不是分数，而是三类**原料**：

| 产物 | 喂给谁 |
|---|---|
| 越界反例（满足 entry 却该被挡住） | `invalid_when` 的候选谓词 |
| 边界反例 | 准入闸门的 held-out 任务 |
| 反例证据 | 蒸馏的"反例"字段 |

可计算的那部分先做掉：**从已记录的反例里差出区分特征**，反推边界谓词。
这一步之所以重要，是因为 `invalid_when` 一直靠人写，而人写不出来正因为它
需要"知道会怎么错"——现在这个信息从数据里来。

立场：**只产出建议，不自动写入**。一条反例就改边界，等于用单样本过拟合。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import AssetSet, get_path


MISENTRY = "misentry"      # 满足 entry 但实际不该走
BOUNDARY = "boundary"      # 靠边、希望纳入 held-out 观察


@dataclass
class Counterexample:
    route_id: str
    task_id: str
    kind: str
    suggested_invalid_when: list[str] = field(default_factory=list)
    distinguishing: dict[str, Any] = field(default_factory=dict)
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_id": self.route_id,
            "task_id": self.task_id,
            "kind": self.kind,
            "suggested_invalid_when": list(self.suggested_invalid_when),
            "distinguishing": dict(self.distinguishing),
            "evidence": self.evidence,
        }

    def describe(self) -> str:
        sugg = " 或 ".join(self.suggested_invalid_when) or "（无区分特征）"
        return f"[{self.kind}] {self.route_id} ← {self.task_id}: 建议 {sugg}（{self.evidence}）"


def _values_seen(keys: Iterable[str], states: Iterable[dict[str, Any]]) -> dict[str, set]:
    seen: dict[str, set] = {k: set() for k in keys}
    for state in states:
        for key in keys:
            value = get_path(state, key)
            try:
                seen[key].add(value)
            except TypeError:
                # 复合值不可哈希，也不适合写进谓词
                continue
    return seen


def distinguishing_features(
    bad_state: dict[str, Any],
    good_states: list[dict[str, Any]],
) -> dict[str, Any]:
    """在"坏样本"和"好样本"之间找能区分它们的键值。

    规则很朴素：某个键在好样本里**从没出现过**的这个取值，就是候选边界。
    朴素是有意的——复杂的判别会引入新的假设，而这里要的是可复核的证据。
    """
    if not good_states:
        return {}
    keys = [k for k in bad_state if not k.startswith("_")]
    seen = _values_seen(keys, good_states)
    out: dict[str, Any] = {}
    for key in keys:
        value = bad_state.get(key)
        if isinstance(value, (dict, list)):
            continue  # 复合值不适合直接写进谓词
        if value not in seen[key]:
            out[key] = value
    return out


def counterexamples(
    assets: AssetSet,
    route_id: str,
    samples: Iterable[tuple[dict[str, Any], Any]],
) -> list[Counterexample]:
    """从 (task, RunResult) 样本里挖反例。

    `RunResult` 只要求有 `route / deviation / validated / success`，所以入参写成 Any
    以免把这个模块绑死在训练期 runner 上。

    对照组的口径是**成功样本**，不是"同一条路线的好样本"——因为一条失败的路线
    可能一条成功样本都没有（任务都走到更具体的路线去了）。要找的是"成功长什么样
    对比这次失败长什么样"。
    """
    good_states = [
        task["state"] for task, res in samples
        if res.success and not res.deviation
    ]
    found: list[Counterexample] = []
    for task, res in samples:
        if res.route != route_id or not res.deviation:
            continue
        feats = distinguishing_features(task["state"], good_states)
        suggestions = [f"{k} == {v}" for k, v in feats.items()]
        found.append(
            Counterexample(
                route_id=route_id,
                task_id=task.get("id", "?"),
                kind=MISENTRY,
                suggested_invalid_when=suggestions,
                distinguishing=feats,
                evidence="命中了入口条件但中途偏离" + (
                    f"；与已验证样本的差异：{sorted(feats)}" if feats else ""
                ),
            )
        )
    return found


def heldout_from(examples: Iterable[Counterexample], tasks: dict[str, dict]) -> list[dict]:
    """把反例变成准入闸门用的 held-out 任务。

    期望是**不该按原样走通**——所以这些样本判的是"边界是否收住了"，
    不是"能不能完成"。
    """
    out: list[dict] = []
    for ex in examples:
        task = tasks.get(ex.task_id)
        if task is None:
            continue
        out.append({
            "id": task["id"],
            "state": dict(task["state"]),
            "expectation": "reject_or_deviate",
            "reason": ex.evidence,
        })
    return out


def apply_suggestions(assets: AssetSet, examples: Iterable[Counterexample]) -> AssetSet:
    """给出一份**打了补丁的副本**，原对象不动。

    不直接写盘、不直接改原资产——边界变更要走工厂的评审与准入。
    """
    clone = copy.deepcopy(assets)
    for ex in examples:
        if ex.route_id not in clone.assets:
            continue
        route = clone.assets[ex.route_id]
        for pred in ex.suggested_invalid_when:
            if pred not in route.invalid_when:
                route.invalid_when.append(pred)
    return clone


def summary(examples: Iterable[Counterexample]) -> str:
    items = list(examples)
    if not items:
        return "无反例：该路线在已有样本上没有出现偏离"
    lines = [ex.describe() for ex in items]
    covered = {p for ex in items for p in ex.suggested_invalid_when}
    lines.append(f"共 {len(items)} 条反例，产生 {len(covered)} 个候选谓词 "
                 f"（需人工确认后写入 invalid_when）")
    return "\n".join(lines)
