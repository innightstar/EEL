"""工具层：流的"动作"落到具体实现。

骨架自带一个玩具域（build 修复），用来演示路线收益、误进、噪声地板、死资产扫描。
真实系统的工具层就是你的 Agent 平台，这里只实现 Runner 需要的接口。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Callable

from .model import Action


@dataclass
class StepOutcome:
    ok: bool
    note: str = ""


ToolFn = Callable[[dict[str, Any], dict[str, Any]], StepOutcome]

# 组合动作的保留工具名：把多个动作放进同一个决策点。
COMPOSE_TOOL = "compose"


def digest(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


class Toolbox:
    def __init__(self) -> None:
        self._tools: dict[str, ToolFn] = {}

    def register(self, name: str, fn: ToolFn) -> None:
        self._tools[name] = fn

    def has(self, name: str) -> bool:
        return name in self._tools

    def call(self, action: Action, state: dict[str, Any]) -> StepOutcome:
        # 组合动作：把多个动作放进**同一个决策点**执行。
        # 这是"合并两条流"的落地形式——省掉的不是工具调用，而是它们之间的那次决策
        # 以及该决策要背的上下文。
        if action.tool == COMPOSE_TOOL:
            parts = action.args.get("of") or []
            if not parts:
                return StepOutcome(False, "compose 缺少子动作")
            notes: list[str] = []
            for part in parts:
                sub = Action(tool=part.get("tool", ""), args=part.get("args") or {})
                outcome = self.call(sub, state)
                notes.append(outcome.note)
                if not outcome.ok:
                    return StepOutcome(False, f"compose 子动作失败({sub.tool}): {outcome.note}")
            return StepOutcome(True, "compose: " + " | ".join(n for n in notes if n))
        fn = self._tools.get(action.tool)
        if fn is None:
            return StepOutcome(ok=False, note=f"unknown tool {action.tool!r}")
        # 工具原地修改 state（与真实 Agent 平台一致的语义：动作改变环境）
        return fn(state, action.args)


# --------------------------------------------------------------------------
# 玩具域：修复一个坏掉的构建
#
# 状态键同时充当"外部状态句柄"（effect_handles），所以效应闭包可以从状态读写
# 关系直接派生。
# --------------------------------------------------------------------------


def _inspect(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    state["cause_known"] = True
    return StepOutcome(ok=True, note="cause identified")


def _install(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    # 注意：不要求 cause_known。路线的入口条件已经确立了"病因是什么"，
    # 所以走路线时可以直接装依赖——这正是路线省下来的那一步。
    if state.get("cause") != "missing_dep":
        return StepOutcome(ok=False, note=f"install irrelevant for cause={state.get('cause')}")
    state["build"] = "fixed"
    return StepOutcome(ok=True, note="dependency installed")


def _clear_cache(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    if state.get("cause") != "stale_cache":
        return StepOutcome(ok=False, note=f"cache clear irrelevant for cause={state.get('cause')}")
    state["cache_cleared"] = True
    state["build"] = "fixed"
    return StepOutcome(ok=True, note="cache cleared")


def _rebuild(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    if state.get("build") != "fixed":
        return StepOutcome(ok=False, note="nothing to rebuild: build not fixed")
    state["build"] = "ok"
    return StepOutcome(ok=True, note="build ok")


def _resolve(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    """手工解决依赖冲突——目前只有探索段会用，所以是"未沉淀的原料"。"""
    if state.get("cause") != "dep_conflict":
        return StepOutcome(ok=False, note=f"resolve irrelevant for cause={state.get('cause')}")
    state["build"] = "fixed"
    return StepOutcome(ok=True, note="dependency conflict resolved")


def _run_tests(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
    if state.get("build") != "ok":
        return StepOutcome(ok=False, note="cannot test: build not ok")
    state["tests"] = "pass"
    return StepOutcome(ok=True, note="tests pass")


def demo_toolbox() -> Toolbox:
    box = Toolbox()
    box.register("inspect", _inspect)
    box.register("install", _install)
    box.register("clear_cache", _clear_cache)
    box.register("resolve", _resolve)
    box.register("rebuild", _rebuild)
    box.register("run_tests", _run_tests)
    return box
