"""AgentSet：特化后专职 Agent 的集合，工厂的交付物。

一个 manifest 就是"权重文件"：**锁定的资产快照** + 类边界 + 版本指纹。
锁定的意思是**存内容而不是存引用**——否则工厂一改，跑着的 AgentSet 会悄悄变，
而推理期没有 trace 可以发现这种变化。

两个硬约束：

1. **schema 是工厂与产物之间的 ABI。** 不兼容就拒绝加载，不要勉强跑。
   推理期没有 trace，跑错了查不出来。
2. **每个 Agent 有自己的边界与入口。** AgentSet 只负责"谁接这个任务"，
   不负责编排（需要编排的任务应该在工厂里长成一条 route，而不是在这里拼接）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .model import DELEGATE_TOOL, Asset, AssetSet, Precondition


# 当前 schema 版本。工厂升级资产格式时递增；kernel 只保证支持 N 与 N-1。
SCHEMA_VERSION = 3
SUPPORTED_SCHEMAS = frozenset({SCHEMA_VERSION, SCHEMA_VERSION - 1})


class SchemaIncompatible(RuntimeError):
    pass


@dataclass
class AgentBoundary:
    """这个 Agent 接什么样的任务。"""

    task_class: str
    entry: Precondition = field(default_factory=Precondition)
    invalid_when: list[str] = field(default_factory=list)

    def matches(self, state: dict[str, Any]) -> tuple[bool, str]:
        if not self.entry.matches(state):
            return False, "entry"
        for expr in self.invalid_when:
            from .model import _eval_predicate

            if _eval_predicate(expr, state):
                return False, f"invalid_when:{expr}"
        return True, "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_class": self.task_class,
            "entry": self.entry.to_dict(),
            "invalid_when": list(self.invalid_when),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AgentBoundary":
        return cls(
            task_class=raw.get("task_class", "unknown"),
            entry=Precondition.from_dict(raw.get("entry")),
            invalid_when=list(raw.get("invalid_when") or []),
        )


@dataclass
class AgentManifest:
    """一个专职 Agent。`route` 是它唯一的执行入口。"""

    id: str
    boundary: AgentBoundary
    route: str
    assets: dict[str, dict[str, Any]] = field(default_factory=dict)  # 锁定快照
    regression: list[str] = field(default_factory=list)
    factory_commit: str = "dev"
    schema: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "schema": self.schema,
            "boundary": self.boundary.to_dict(),
            "route": self.route,
            "regression": list(self.regression),
            "factory_commit": self.factory_commit,
            "assets": dict(self.assets),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AgentManifest":
        return cls(
            id=raw["id"],
            boundary=AgentBoundary.from_dict(raw.get("boundary") or {}),
            route=raw["route"],
            assets=dict(raw.get("assets") or {}),
            regression=list(raw.get("regression") or []),
            factory_commit=raw.get("factory_commit", "dev"),
            schema=int(raw.get("schema", 0)),
        )

    # ---- 加载 ----

    def check_schema(self) -> None:
        if self.schema not in SUPPORTED_SCHEMAS:
            raise SchemaIncompatible(
                f"{self.id}: schema {self.schema} 不受支持（当前支持 {sorted(SUPPORTED_SCHEMAS)}）"
            )

    def locked_assets(self) -> AssetSet:
        """从快照重建资产集——不读工厂的仓库。"""
        self.check_schema()
        assets: dict[str, Asset] = {}
        for aid, raw in self.assets.items():
            assets[aid] = Asset.from_dict(raw)
        roots = [a.id for a in assets.values() if a.children or a.id == self.route]
        return AssetSet(assets=assets, roots=sorted(roots))

    def matches(self, state: dict[str, Any]) -> tuple[bool, str]:
        return self.boundary.matches(state)


@dataclass
class AgentSetManifest:
    id: str
    agents: list[AgentManifest] = field(default_factory=list)
    schema: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "schema": self.schema,
            "agents": [a.to_dict() for a in self.agents],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AgentSetManifest":
        return cls(
            id=raw["id"],
            agents=[AgentManifest.from_dict(a) for a in raw.get("agents", [])],
            schema=int(raw.get("schema", 0)),
        )

    # ---- 持久化 ----

    def save(self, path: Path | str) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: Path | str) -> "AgentSetManifest":
        manifest = cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        if manifest.schema not in SUPPORTED_SCHEMAS:
            raise SchemaIncompatible(
                f"{manifest.id}: schema {manifest.schema} 不受支持"
                f"（当前支持 {sorted(SUPPORTED_SCHEMAS)}）"
            )
        return manifest

    # ---- 分派 ----

    def dispatch(self, state: dict[str, Any]) -> AgentManifest | None:
        """最具体者胜；无认领返回 None（由调用方拒绝，不做最近邻兜底）。"""
        claimed = [a for a in self.agents if a.matches(state)[0]]
        if not claimed:
            return None

        def specificity(agent: AgentManifest) -> int:
            return len(agent.boundary.entry.all_of) + len(agent.boundary.entry.any_of)

        return sorted(claimed, key=lambda a: (-specificity(a), a.id))[0]

    def coverage_stats(self, states: Iterable[dict[str, Any]]) -> dict[str, float]:
        """多重认领率 / 无人认领率——边界重叠与覆盖缺口的实测口径。

        entry skill 是模型驱动的，边界无法在语法上比较，只能实测。
        """
        total = 0
        multi = 0
        none = 0
        for state in states:
            total += 1
            claimed = [a for a in self.agents if a.matches(state)[0]]
            if not claimed:
                none += 1
            elif len(claimed) > 1:
                multi += 1
        if total == 0:
            return {"n": 0, "multi_claim_rate": 1.0, "no_claim_rate": 1.0}
        return {
            "n": total,
            "multi_claim_rate": multi / total,
            "no_claim_rate": none / total,
        }


def compile_agent(
    assets: AssetSet,
    route_id: str,
    agent_id: str,
    task_class: str,
    regression: Iterable[str] = (),
    factory_commit: str = "dev",
) -> AgentManifest:
    """把一条路线及其子树锁成专职 Agent。"""
    boundary = AgentBoundary(
        task_class=task_class,
        entry=assets[route_id].entry,
        invalid_when=list(assets[route_id].invalid_when),
    )
    reachable: list[str] = []
    stack = [route_id]
    seen: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur in seen or cur not in assets:
            continue
        seen.add(cur)
        reachable.append(cur)
        stack.extend(assets[cur].children)
        # 跟随委派边：子代理要跑的子路由也必须在锁定快照里，否则推理期会
        # 撞上"目标不在快照"的结构错误——那是编译期该发现的问题。
        action = assets[cur].action
        if action is not None and action.tool == DELEGATE_TOOL:
            target = action.args.get("route")
            if target:
                stack.append(str(target))

    return AgentManifest(
        id=agent_id,
        boundary=boundary,
        route=route_id,
        assets={aid: assets[aid].to_dict() for aid in reachable},
        regression=list(regression),
        factory_commit=factory_commit,
    )


def compile_agentset(
    assets: AssetSet,
    specs: Iterable[dict[str, Any]],
    set_id: str,
    factory_commit: str = "dev",
) -> AgentSetManifest:
    """批量编译。每条 spec: {agent_id, route_id, task_class, regression}"""
    agents = [
        compile_agent(
            assets,
            route_id=spec["route_id"],
            agent_id=spec["agent_id"],
            task_class=spec["task_class"],
            regression=spec.get("regression", []),
            factory_commit=factory_commit,
        )
        for spec in specs
    ]
    return AgentSetManifest(id=set_id, agents=agents)
