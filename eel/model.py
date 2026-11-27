"""流元模型（flow-element model）。

点（Point）= Agent 的决策位置，是路线上的一个节点。
流（Flow）  = 该决策对应的动作。
入口条件（Precondition）= 何时该走这条路线。资产是**可选路线**，不是规格，
所以 precondition 是一等字段。

最小资产 = 一个点 + 入口条件 + 流。
资产树   = 点嵌套组合而成。
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Iterator


def _as_origin(raw: Any) -> dict[str, Any]:
    """origin 允许写成字符串（例如合并产的 `"merged"`），统一归一成 dict。

    之前 from_dict 直接 `dict(raw)`，遇到字符串会抛 ValueError——这类"类型放宽了
    但序列化没跟上"的问题，只在真实换域时才会暴露。
    """
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw:
        return {"source": raw}
    return {}


class AssetKind(str, Enum):
    ROUTE = "route"          # 路线片段（可含子资产）
    FLOW = "flow"            # 最小资产：一个点 + 一条流
    SCRIPT = "script"        # 确定性脚本，零 token 执行
    WORKFLOW = "workflow"    # 执行流：决定拓扑
    KNOWLEDGE = "knowledge"  # 泛用资产（无因果结构），不参与消融


class Durability(str, Enum):
    INVARIANT = "invariant"      # 环境 / 任务不变量，跨模型有效
    MODEL_PATCH = "model_patch"  # 模型缺陷补丁，随模型版本过期


class Hypothesis(str, Enum):
    """这条决策背后的假设类型。它决定资产能不能随模型升级存活。"""

    CAUSE = "cause"            # 因果：因为 X，所以做 Y
    SHORTCUT = "shortcut"      # 捷径：跳过某步仍然安全
    TOOL_QUIRK = "tool_quirk"  # 工具怪癖：这个工具必须这样用
    UNKNOWN = "unknown"


# 内部资产 = 可消融、可归因、可变异的那一层
INTERNAL_KINDS = frozenset(
    {AssetKind.ROUTE, AssetKind.FLOW, AssetKind.SCRIPT, AssetKind.WORKFLOW}
)

# 委派：action.tool == DELEGATE_TOOL 时展开成子代理调用。
# args["route"] 指定子路由；该资产的 reads 就是子代理的上下文切片。
# 定义在 kernel 里，因为训练期（runner）与推理期（serve）都要用它。
DELEGATE_TOOL = "delegate"
MAX_DELEGATE_DEPTH = 5


def get_path(state: dict[str, Any], path: str) -> Any:
    """取点分路径的值，缺失返回 None。"""
    cur: Any = state
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


_get = get_path  # 兼容内部旧名字


def _eval_predicate(expr: str, state: dict[str, Any]) -> bool:
    """极简谓词。骨架够用，正式实现应换成受控的表达式解释器。

    支持： `a.b == literal` / `a.b != literal` / `a.b`（真值判断）
    """
    expr = expr.strip()
    if not expr:
        return True
    for op in ("==", "!="):
        if op in expr:
            left, right = expr.split(op, 1)
            actual = _get(state, left.strip())
            expected = right.strip().strip("'\"")
            eq = str(actual) == expected
            return eq if op == "==" else not eq
    return bool(_get(state, expr))


@dataclass
class Precondition:
    """入口条件。空条件 = 永远可进（危险，默认应避免）。"""

    all_of: list[str] = field(default_factory=list)
    any_of: list[str] = field(default_factory=list)

    def matches(self, state: dict[str, Any]) -> bool:
        if self.any_of and not any(_eval_predicate(e, state) for e in self.any_of):
            return False
        return all(_eval_predicate(e, state) for e in self.all_of)

    def is_empty(self) -> bool:
        return not self.all_of and not self.any_of

    def to_dict(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        if self.all_of:
            out["all_of"] = list(self.all_of)
        if self.any_of:
            out["any_of"] = list(self.any_of)
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "Precondition":
        raw = raw or {}
        return cls(
            all_of=list(raw.get("all_of", [])),
            any_of=list(raw.get("any_of", [])),
        )

    def explain(self, state: dict[str, Any]) -> dict[str, bool]:
        """入口判定的依据——必须进 trace，否则误进不可观测（§2.5）。"""
        detail = {e: _eval_predicate(e, state) for e in self.all_of}
        detail.update({f"any:{e}": _eval_predicate(e, state) for e in self.any_of})
        return detail


@dataclass
class Rationale:
    """为什么要做这个决策。

    `claim` 是一条**可被推翻的假设**，不是解释性文字。有了它，变异才有靶子：
    改一条流的时候，你改的是"因为 X 所以做 Y"这个主张。

    `evidence` 是这条主张的来源（episode / trace 编号）。它同时回答了
    "这条资产能活多久"：证据来自环境事实就是长期不变量，来自某次模型行为
    就是模型补丁。

    `reasoning` 是**判断链**：从线索到结论之间被跳过的中间前提。人写报告时
    最容易被省掉的就是这一段，而它恰好是资产失效时最容易出错的地方。
    """

    claim: str = ""
    evidence: list[str] = field(default_factory=list)
    reasoning: str = ""
    hypothesis: str = Hypothesis.UNKNOWN.value

    def is_empty(self) -> bool:
        return not self.claim.strip()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.claim:
            out["claim"] = self.claim
        if self.evidence:
            out["evidence"] = list(self.evidence)
        if self.reasoning:
            out["reasoning"] = self.reasoning
        if self.hypothesis and self.hypothesis != Hypothesis.UNKNOWN.value:
            out["hypothesis"] = self.hypothesis
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "Rationale":
        raw = raw or {}
        return cls(
            claim=raw.get("claim", ""),
            evidence=list(raw.get("evidence", [])),
            reasoning=raw.get("reasoning", ""),
            hypothesis=raw.get("hypothesis", Hypothesis.UNKNOWN.value),
        )


@dataclass
class Action:
    """流的动作。骨架用工具名 + 参数表示。"""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": dict(self.args)}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Action":
        return cls(tool=raw["tool"], args=dict(raw.get("args", {})))


@dataclass
class Asset:
    """一个资产节点。kind=FLOW 时是"最小资产"，kind=ROUTE 时可含 children。"""

    id: str
    kind: AssetKind
    entry: Precondition = field(default_factory=Precondition)
    why: Rationale = field(default_factory=Rationale)
    action: Action | None = None
    # 后置条件。三种写法都合法（见 assertlang）：
    #   {"handle": 值}               旧写法，等价于相等
    #   ["tests == pass", ...]       新写法，单条原子
    #   {"all": [...], "any": [...]} 复合
    # 不能只当 dict —— 换用新写法后 `dict(self.expects)` 会直接崩。
    expects: Any = field(default_factory=dict)
    reads: list[str] = field(default_factory=list)   # 读取的外部状态句柄
    writes: list[str] = field(default_factory=list)  # 写入的外部状态句柄
    children: list[str] = field(default_factory=list)
    safe_to_explore: bool = True
    durability: Durability = Durability.INVARIANT
    origin: dict[str, str] = field(default_factory=dict)  # {task_class, task_id}
    invalid_when: list[str] = field(default_factory=list)  # 显式失效边界：命中即不可用
    version: int = 1
    notes: str = ""

    def applies(self, state: dict[str, Any]) -> tuple[bool, str]:
        """这条资产此刻是否可用。返回 (可用, 原因)。

        `entry` 说"何时该走"，`invalid_when` 说"何时不该走"。后者是显式的
        失效边界——它比"把 entry 写得更窄"更好维护，因为边界往往是后发现的：
        先有适用条件，误进之后补一条排除项，而不是推翻原条件。
        """
        if not self.entry.matches(state):
            return False, "entry"
        for expr in self.invalid_when:
            if _eval_predicate(expr, state):
                return False, f"invalid_when:{expr}"
        return True, "ok"

    def entry_basis(self, state: dict[str, Any]) -> dict[str, bool]:
        """进路判定的完整依据——含失效边界，都要进 trace。"""
        basis = self.entry.explain(state)
        for expr in self.invalid_when:
            basis[f"invalid:{expr}"] = _eval_predicate(expr, state)
        return basis

    # ---- 序列化 ----

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "entry": self.entry.to_dict(),
            "why": self.why.to_dict(),
            "action": self.action.to_dict() if self.action else None,
            "expects": copy.deepcopy(self.expects),
            "reads": list(self.reads),
            "writes": list(self.writes),
            "children": list(self.children),
            "safe_to_explore": self.safe_to_explore,
            "durability": self.durability.value,
            "origin": copy.deepcopy(self.origin),
            "invalid_when": list(self.invalid_when),
            "version": self.version,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Asset":
        action = raw.get("action")
        return cls(
            id=raw["id"],
            kind=AssetKind(raw["kind"]),
            entry=Precondition.from_dict(raw.get("entry")),
            why=Rationale.from_dict(raw.get("why")),
            action=Action.from_dict(action) if action else None,
            expects=copy.deepcopy(raw.get("expects") or {}),
            reads=list(raw.get("reads", [])),
            writes=list(raw.get("writes", [])),
            children=list(raw.get("children", [])),
            safe_to_explore=bool(raw.get("safe_to_explore", True)),
            durability=Durability(raw.get("durability", "invariant")),
            origin=_as_origin(raw.get("origin")),
            invalid_when=list(raw.get("invalid_when") or []),
            version=int(raw.get("version", 1)),
            notes=raw.get("notes", ""),
        )

    def is_internal(self) -> bool:
        return self.kind in INTERNAL_KINDS


@dataclass
class AssetSet:
    """一组资产 + 根节点。唯一事实源是 git 里的这些 JSON，图只是投影。"""

    assets: dict[str, Asset] = field(default_factory=dict)
    roots: list[str] = field(default_factory=list)

    # ---- 容器语义 ----

    def __getitem__(self, asset_id: str) -> Asset:
        return self.assets[asset_id]

    def __contains__(self, asset_id: str) -> bool:
        return asset_id in self.assets

    def __iter__(self) -> Iterator[Asset]:
        return iter(self.assets.values())

    def __len__(self) -> int:
        return len(self.assets)

    def internal(self) -> list[Asset]:
        return [a for a in self.assets.values() if a.is_internal()]

    def knowledge(self) -> list[Asset]:
        return [a for a in self.assets.values() if a.kind is AssetKind.KNOWLEDGE]

    # ---- 路线语义 ----

    def children_of(self, asset_id: str, disabled: frozenset[str] = frozenset()) -> list[str]:
        asset = self.assets.get(asset_id)
        if asset is None:
            return []
        return [c for c in asset.children if c in self.assets and c not in disabled]

    def traverse(self, root_id: str, disabled: frozenset[str] = frozenset()) -> list[Asset]:
        """先序展开一条路线。被禁用的资产（消融）直接跳过。"""
        out: list[Asset] = []

        def walk(aid: str) -> None:
            asset = self.assets.get(aid)
            if asset is None or aid in disabled:
                return
            out.append(asset)
            for child in self.children_of(aid, disabled):
                walk(child)

        walk(root_id)
        return out

    def enables(self, asset_id: str) -> list[str]:
        """结构上的"带来了什么"：谁的读依赖它的写。

        这是**可计算**的，所以不存进资产（存了会漂移）。而"价值上带来了什么"
        （省几步）是**测量**出来的，必须留在 trace / 消融层，按版本键存——
        写进资产就等于把当前模型的数值冻结成了长期资产的一部分。
        """
        asset = self.assets.get(asset_id)
        if asset is None:
            return []
        written = set(asset.writes)
        if not written:
            return []
        return sorted(
            a.id
            for a in self.assets.values()
            if a.id != asset_id and written & set(a.reads)
        )

    def candidate_routes(        self,
        state: dict[str, Any],
        disabled: frozenset[str] = frozenset(),
        explore_propensity: float = 0.0,
        rng: Any = None,
    ) -> list[str]:
        """返回入口条件成立的路线。

        注意：这里只做**进路判定**，不排序、不做检索学习。
        explore_propensity > 0 时按概率把最匹配的路线也排除（检索随机化，用于
        拿可识别的归因数据；见 §8.4）。测量时必须置 0。
        """
        matched = [
            a.id
            for a in self.assets.values()
            if a.kind is AssetKind.ROUTE
            and a.id not in disabled
            and a.applies(state)[0]
        ]
        if matched and explore_propensity > 0 and rng is not None:
            if rng.random() < explore_propensity:
                return []
        return matched

    # ---- 加载 / 保存 ----

    @classmethod
    def load(cls, nodes_dir: Path) -> "AssetSet":
        assets: dict[str, Asset] = {}
        for path in sorted(Path(nodes_dir).glob("*.json")):
            raw = json.loads(path.read_text(encoding="utf-8"))
            asset = Asset.from_dict(raw)
            assets[asset.id] = asset
        roots = [a.id for a in assets.values() if a.kind is AssetKind.ROUTE]
        return cls(assets=assets, roots=sorted(roots))

    def to_dicts(self) -> dict[str, dict[str, Any]]:
        return {aid: a.to_dict() for aid, a in self.assets.items()}
