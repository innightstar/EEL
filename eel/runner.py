"""Runner：走路线 / 自由探索 / deviation 标记。

核心语义（§0）：资产是**可选路线**，不是规格。
- 入口条件成立 → 走路线（第 1 级）
- 不成立或走失败 → 自由探索（第 2 级），并打 deviation 标记
- 消融 = 撤回一条高速路 → Agent 回落自由探索（**恢复自然状态**，不是人为干预）

所以消融不产生分布偏移——这是这套结构相对普通消融实验的最大优势。
"""

from __future__ import annotations

import random
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from .timeout import Policy as _TimeoutPolicy, StepTimer, requests_from
from .cost import (
    BASE_PER_STEP,
    context_tokens,
    instruction_tokens,
    text_tokens,
    value_tokens,
)
from .evaluate import Outcome, evaluate, task_done
from .model import Action, Asset, AssetKind, AssetSet, DELEGATE_TOOL
from .tools import Toolbox, digest
from .trace import TraceRecord, Tracer
from .verify import check_expects, describe_failures


MAX_STEPS_DEFAULT = 12


@dataclass
class RunResult:
    task_id: str
    success: bool
    steps: int
    confidence: float
    deviation: bool
    area: int = 0  # 上下文面积（估算 token），比步数更真的成本
    explore_steps: int = 0  # 其中有多少步是自由探索（就绪度的关键信号）
    used_assets: list[str] = field(default_factory=list)
    validated: list[str] = field(default_factory=list)  # 后置条件成立的资产
    state: dict[str, Any] = field(default_factory=dict)
    trace_path: Path | None = None
    outcome: Outcome | None = None
    route: str | None = None
    task_class: str = "unknown"
    model_version: str = "unknown"


class ExploreAgent:
    """自由探索策略。真实系统里这里就是 LLM，"自行发挥"。

    `waste_prob` 引入冗余步：用来演示噪声地板——探索段的方差是贡献估计的下限。
    """

    def __init__(self, waste_prob: float = 0.0) -> None:
        self.waste_prob = waste_prob

    def next_tool(self, state: dict[str, Any], rng: random.Random) -> str:
        if self.waste_prob > 0 and rng.random() < self.waste_prob:
            # 冗余动作：再诊断一次（无害但费一步）
            return "inspect"
        # 终态优先判断，否则会在 install / rebuild 之间来回振荡
        if state.get("build") == "ok":
            return "run_tests"
        if state.get("build") == "fixed":
            return "rebuild"
        if not state.get("cause_known"):
            return "inspect"
        cause = state.get("cause")
        if cause == "missing_dep":
            return "install"
        if cause == "stale_cache":
            return "clear_cache"
        if cause == "dep_conflict":
            return "resolve"
        return "inspect"


def _specificity(asset: Asset) -> int:
    return len(asset.entry.all_of) + len(asset.entry.any_of)


def pick_most_specific(assets: AssetSet, matched: list[str]) -> str | None:
    """最具体的入口条件优先——这是降低"误进"的第一道策略（§2.5）。"""
    if not matched:
        return None
    return sorted(matched, key=lambda aid: (-_specificity(assets[aid]), aid))[0]


def _propensity(matched: list[str], chosen: str | None, explore_p: float) -> dict[str, float]:
    """倾向分必须落 trace：随机化没有倾向分 = 只有方差，没有可识别性。"""
    prop: dict[str, float] = {}
    if explore_p > 0:
        prop["explore"] = explore_p
    rest = max(0.0, 1.0 - explore_p)
    if matched and rest > 0:
        each = rest / len(matched)
        for m in matched:
            prop[m] = each
    elif rest > 0:
        prop["explore"] = prop.get("explore", 0.0) + rest
    if chosen is None and "explore" not in prop:
        prop["explore"] = 1.0
    total = sum(prop.values())
    if total > 0:
        prop = {k: round(v / total, 6) for k, v in prop.items()}
    return prop


class Runner:
    def __init__(
        self,
        assets: AssetSet,
        toolbox: Toolbox,
        agent: ExploreAgent | None = None,
        run_dir: Path | str = Path("runs"),
        model_version: str = "fake-1",
        asset_set_commit: str = "dev",
        evaluator_version: str = "ev-1",
        watchdog: Any | None = None,
        timeout_policy: Any | None = None,
    ) -> None:
        self.assets = assets
        self.toolbox = toolbox
        self.agent = agent or ExploreAgent()
        self.run_dir = Path(run_dir)
        self.model_version = model_version
        self.asset_set_commit = asset_set_commit
        self.evaluator_version = evaluator_version
        # 活性保证：不打断的任务必须能自己结束（见 watchdog.py）
        self.watchdog = watchdog
        # 单步超时策略；None 时在执行时按 specs/timeouts.json 加载
        self.timeout_policy = timeout_policy

    # ------------------------------------------------------------------

    def run(
        self,
        task: dict[str, Any],
        disabled: frozenset[str] = frozenset(),
        seed: int = 0,
        explore_propensity: float = 0.0,
        max_steps: int = MAX_STEPS_DEFAULT,
        human_score: float | None = None,
    ) -> RunResult:
        task_id = task["id"]
        state: dict[str, Any] = dict(task["state"])
        rng = random.Random(seed)
        # 任务 id 可能带路径分隔符或冒号（委派子任务就是 `父::子`），
        # 直接拿来当文件名在 Windows 上会 OSError，所以要净化。
        safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", task_id)
        trace_path = self.run_dir / f"{safe_id}-s{seed}-{uuid.uuid4().hex[:6]}.jsonl"
        tracer = Tracer(trace_path)

        steps = 0
        area = 0          # 上下文面积 = Σ 每步上下文长度
        # 初始上下文就是任务本身（需求 + 现场）。它每一步都要被带上——这正是
        # 委派能省的东西：子代理只看 reads 声明的切片，不看这一坨。
        history = context_tokens(state)
        used: list[str] = []
        validated: list[str] = []
        deviation = False
        seq = 0
        task_class = str(task.get("task_class", "unknown"))
        # 完成判据由任务自己声明（默认保持玩具域的 tests == pass）。
        # 写死在核心里会让别的域被判 "route finished but task not done"。
        _done_expr = task.get("done")

        def _done(s: dict[str, Any]) -> bool:
            return task_done(s, _done_expr)

        # 单步超时：每个既定步骤一个默认值；模型可请求覆盖，但有上下界
        timeout_policy = self.timeout_policy or _TimeoutPolicy.load()
        timeout_requests = requests_from(task)
        timer = StepTimer()

        def _step_budget(asset_id: str, tool: str) -> tuple[float, str]:
            req = timeout_requests.get(asset_id) or {}
            return timeout_policy.resolve(tool, req.get("seconds"),
                                          req.get("reason", ""))

        # 看门狗：卡住就停，并把原因带进终局。`stop` 一旦有值，两个循环都退出。
        stop: Any | None = None
        timeout_hits: list[str] = []
        if self.watchdog is not None:
            self.watchdog.start()

        def _check_budget() -> bool:
            nonlocal stop
            if self.watchdog is None or stop is not None:
                return stop is not None
            stop = self.watchdog.check(state, steps, area)
            return stop is not None


        # ---- 第 1 级：进路判定 ----
        matched = self.assets.candidate_routes(
            state, disabled=disabled, explore_propensity=explore_propensity, rng=rng
        )
        route = pick_most_specific(self.assets, matched) if matched else None
        prop = _propensity(matched, route, explore_propensity)

        if route is not None:
            route_asset = self.assets[route]
            basis = route_asset.entry_basis(state)
            used.append(route)
            for asset in self.assets.traverse(route, disabled):
                if _check_budget():
                    break
                if asset.action is None:
                    continue
                # 委派分支不经过计时器，但 emit 会引用这两个变量
                timeout_note = ""
                step_seconds = 0.0
                step_timed_out = False
                # 流也可以有入口条件：不满足就**跳过**（不是失败）。
                # 这让一条路线能带条件分支，例如「只有 cause==test_file_bug 才修测试」。
                # 以前入口条件只用来选路线，流级别等于没用上。
                if asset.entry and not asset.entry.is_empty() and not asset.entry.matches(state):
                    # 记一条 skipped：入口条件不满足而跳过的流必须可观测，
                    # 否则「为什么没用那条流」永远查不出来。
                    tracer.emit(TraceRecord(
                        task_id=task_id, seq=seq, asset_id=asset.id,
                        entry_basis=asset.entry.explain(state),
                        outcome="skipped", postcondition_ok=None,
                        model_version=self.model_version,
                        asset_set_commit=self.asset_set_commit,
                        evaluator_version=self.evaluator_version,
                    ))
                    seq += 1
                    continue
                before = {k: state.get(k) for k in asset.reads}
                state_before = context_tokens(state)

                if asset.action.tool == DELEGATE_TOOL:
                    # 委派：父层**付一次**自己的上下文（要拿它做委派决策），
                    # 然后交接——之后父上下文收缩为子代理回传的结果。
                    # 子代理只看 reads 切片，历史归零。
                    slice_state = {h: state[h] for h in asset.reads if h in state}
                    ctx = instruction_tokens(asset) + history
                    area += ctx
                    child = Runner(
                        self.assets,
                        self.toolbox,
                        agent=self.agent,
                        run_dir=self.run_dir,
                        model_version=self.model_version,
                        asset_set_commit=self.asset_set_commit,
                        evaluator_version=self.evaluator_version,
                    )
                    sub_res = child.run(
                        {"id": f"{task_id}::{asset.id}", "state": slice_state,
                         "task_class": task_class},
                        disabled=disabled, seed=seed, max_steps=max_steps,
                    )
                    area += sub_res.area          # 子上下文是真实成本，照计
                    steps += 1                    # 委派本身也是一步决策
                    steps += sub_res.steps
                    used.extend(sub_res.used_assets)
                    validated.extend(sub_res.validated)
                    for h in asset.writes:        # 只回传契约声明的句柄
                        if h in sub_res.state:
                            state[h] = sub_res.state[h]
                    # 交接后父上下文收缩为结果摘要，而不是继续背负原来的大状态
                    history = context_tokens({h: state.get(h) for h in asset.writes})
                    outcome_ok = sub_res.success
                    outcome_note = "delegated"
                else:
                    # 这一步看到的上下文 = 指令 + 累积历史
                    ctx = instruction_tokens(asset) + history
                    area += ctx
                    budget_s, timeout_note = _step_budget(asset.id,
                                                         asset.action.tool)
                    timer.start(asset.id, budget_s)
                    outcome = self.toolbox.call(asset.action, state)
                    step_seconds = timer.elapsed()
                    if timer.exceeded():
                        # 事后判定：线程无法被强制打断，跑完才发现超了。
                        # 注意：**副作用不回滚**——产物可能已经写出来了。
                        # 但这次执行仍判失败：否则超时形同虚设。
                        step_timed_out = True
                        timeout_hits.append(asset.id)
                        outcome = type(outcome)(False,
                                                f"超时 {step_seconds:.2f}s > "
                                                f"预算 {budget_s:g}s")
                    history += max(0, context_tokens(state) - state_before)
                    steps += 1
                    outcome_ok = outcome.ok
                    outcome_note = outcome.note
                used.append(asset.id)
                # 后置条件：工具说 ok 不等于效应发生了。这是 Q 的存在理由。
                pc_ok, pc_fail = (
                    check_expects(asset.expects, state) if asset.expects else (True, {})
                )
                # 只有 Q 成立才算"验证通过"——复用证据的计数口径就是它
                if asset.expects and pc_ok:
                    validated.append(asset.id)
                self._emit(
                    tracer,
                    task_id=task_id,
                    seq=seq,
                    point_id=asset.id,
                    parent_point_id=route,
                    asset=asset,
                    candidates=matched,
                    propensity=prop,
                    chosen=route,
                    entry_basis=basis,
                    before=before,
                    after={k: state.get(k) for k in asset.writes},
                    outcome=bool(outcome_ok),
                    postcondition_ok=pc_ok if asset.expects else None,
                    postcondition_detail={**pc_fail,
                                          **({"_timeout": timeout_note}
                                             if timeout_note else {})},
                    context_tokens=ctx,
                    duration_ms=int(step_seconds * 1000),
                )
                seq += 1
                if not outcome_ok or not pc_ok:
                    deviation = True
                    reason = (
                        f"flow failed: {outcome_note}"
                        if not outcome_ok
                        else f"postcondition unmet: {describe_failures(pc_fail)}"
                    )
                    tracer.emit(
                        TraceRecord(
                            task_id=task_id,
                            seq=seq,
                            point_id=asset.id,
                            parent_point_id=route,
                            asset_id=asset.id,
                            deviation=True,
                            deviation_reason=reason,
                            candidates=matched,
                            propensity=prop,
                            chosen=route,
                            chosen_prob=prop.get(route),
                            entry_basis=basis,
                            postcondition_ok=False,
                            postcondition_detail=pc_fail,
                            model_version=self.model_version,
                            asset_set_commit=self.asset_set_commit,
                            evaluator_version=self.evaluator_version,
                        )
                    )
                    seq += 1
                    break
            if not deviation:
                # 路线级后置条件：整条路线承诺的终态
                route_pc_ok, route_pc_fail = (
                    check_expects(route_asset.expects, state)
                    if route_asset.expects
                    else (True, {})
                )
                if not route_pc_ok:
                    deviation = True
                    tracer.emit(
                        TraceRecord(
                            task_id=task_id,
                            seq=seq,
                            point_id=route,
                            asset_id=route,
                            deviation=True,
                            deviation_reason=(
                                "route postcondition unmet: "
                                + describe_failures(route_pc_fail)
                            ),
                            candidates=matched,
                            propensity=prop,
                            chosen=route,
                            chosen_prob=prop.get(route),
                            entry_basis=basis,
                            postcondition_ok=False,
                            postcondition_detail=route_pc_fail,
                            model_version=self.model_version,
                            asset_set_commit=self.asset_set_commit,
                            evaluator_version=self.evaluator_version,
                        )
                    )
                    seq += 1
                elif not _done(state):
                    deviation = True
                    tracer.emit(
                        TraceRecord(
                            task_id=task_id,
                            seq=seq,
                            point_id=route,
                            asset_id=route,
                            deviation=True,
                            deviation_reason="route finished but task not done",
                            candidates=matched,
                            propensity=prop,
                            chosen=route,
                            chosen_prob=prop.get(route),
                            entry_basis=basis,
                            model_version=self.model_version,
                            asset_set_commit=self.asset_set_commit,
                            evaluator_version=self.evaluator_version,
                        )
                    )
                    seq += 1
                else:
                    # 路线级后置条件成立且任务完成 → 这条路线在本任务类上被验证
                    validated.append(route)

        # ---- 第 2 级：自由探索 ----
        explore_steps = 0
        if not _done(state):
            while steps < max_steps and not _done(state):
                if _check_budget():
                    break
                tool = self.agent.next_tool(state, rng)
                state_before = context_tokens(state)
                # 探索不知道自己要读什么，保守按全量状态计入——否则会得出
                # "探索比走路线更省上下文"这种反直觉且错误的结论。
                # 但"全量"仍然是**按句柄计**，不是整坨数据（见 cost.PREVIEW_CAP）。
                ctx = BASE_PER_STEP + text_tokens(tool) + context_tokens(state) + history
                area += ctx
                out = self.toolbox.call(Action(tool=tool), state)
                history += max(0, context_tokens(state) - state_before)
                steps += 1
                explore_steps += 1
                explore_prop = _propensity(matched, None, max(explore_propensity, 0.0))
                tracer.emit(
                    TraceRecord(
                        task_id=task_id,
                        seq=seq,
                        point_id=None,
                        asset_id=None,
                        asset_source="explore",
                        candidates=matched + (["explore"] if "explore" not in matched else []),
                        propensity=explore_prop,
                        chosen="explore",
                        chosen_prob=explore_prop.get("explore"),
                        inputs_digest=digest({"tool": tool}),
                        output_digest=digest(state),
                        effect_handles=[],
                        context_tokens=ctx,
                        outcome="ok" if out.ok else "fail",
                        confidence=None,
                        confidence_source=None,
                        deviation=False,
                        model_version=self.model_version,
                        asset_set_commit=self.asset_set_commit,
                        evaluator_version=self.evaluator_version,
                    )
                )
                seq += 1

        evaluated = evaluate(
            task, state, steps, human_score=human_score,
            evaluator_version=self.evaluator_version,
            done_expr=_done_expr,
        )
        if timeout_hits and evaluated.success:
            # 有步骤超时就算"做完了也不能算过"——预算的意义就在于此
            channels = dict(getattr(evaluated, "channels", {}) or {})
            channels["step_timeout"] = {"steps": timeout_hits}
            evaluated = evaluated.__class__(
                success=False,
                confidence=getattr(evaluated, "confidence", None),
                steps=getattr(evaluated, "steps", steps),
                channels=channels,
                weights_used=getattr(evaluated, "weights_used", {}),
                evaluator_version=getattr(evaluated, "evaluator_version", ""),
            )

        # 看门狗停下的任务：即使还没到 done，也必须有明确终局与原因。
        # 没做完而被预算截断 → abandoned，而不是留在"未完成"这种模糊状态。
        if stop is not None and not evaluated.success:
            stop_detail = getattr(stop, "describe", lambda: str(stop))()
            tracer.emit(TraceRecord(
                task_id=task_id, seq=seq, asset_id="",
                outcome="abandoned", postcondition_ok=None,
                postcondition_detail={"watchdog": stop_detail},
                model_version=self.model_version,
                asset_set_commit=self.asset_set_commit,
                evaluator_version=self.evaluator_version,
            ))
            # Outcome 没有 reason 字段：把原因放进 channels，别硬塞属性
            channels = dict(getattr(evaluated, "channels", {}) or {})
            channels["watchdog"] = {"reason": stop_detail}
            evaluated = evaluated.__class__(
                success=False,
                confidence=getattr(evaluated, "confidence", None),
                steps=getattr(evaluated, "steps", steps),
                channels=channels,
                weights_used=getattr(evaluated, "weights_used", {}),
                evaluator_version=getattr(evaluated, "evaluator_version", ""),
            )
        return RunResult(
            task_id=task_id,
            success=evaluated.success,
            steps=evaluated.steps,
            confidence=evaluated.confidence,
            deviation=deviation,
            area=area,
            explore_steps=explore_steps,
            used_assets=used,
            validated=validated,
            state=state,
            trace_path=trace_path,
            outcome=evaluated,
            route=route,
            task_class=task_class,
            model_version=self.model_version,
        )

    # ------------------------------------------------------------------

    def _emit(
        self,
        tracer: Tracer,
        *,
        task_id: str,
        seq: int,
        point_id: str,
        parent_point_id: str | None,
        asset: Asset,
        candidates: list[str],
        propensity: dict[str, float],
        chosen: str | None,
        entry_basis: dict[str, bool],
        before: dict[str, Any],
        after: dict[str, Any],
        outcome: bool,
        postcondition_ok: bool | None = None,
        postcondition_detail: dict[str, Any] | None = None,
        context_tokens: int = 0,
        duration_ms: int = 0,
    ) -> TraceRecord:
        return tracer.emit(
            TraceRecord(
                task_id=task_id,
                seq=seq,
                point_id=point_id,
                parent_point_id=parent_point_id,
                asset_id=asset.id,
                asset_version=asset.version,
                asset_source="internal",
                candidates=list(candidates),
                propensity=dict(propensity),
                chosen=chosen,
                chosen_prob=propensity.get(chosen) if chosen else None,
                entry_basis=dict(entry_basis),
                inputs_digest=digest(before),
                output_digest=digest(after),
                effect_handles=list(asset.reads) + list(asset.writes),
                postcondition_ok=postcondition_ok,
                postcondition_detail=dict(postcondition_detail or {}),
                context_tokens=context_tokens,
                duration_ms=int(duration_ms or 0),
                outcome="ok" if outcome else "fail",
                confidence=None,
                confidence_source=None,
                model_version=self.model_version,
                asset_set_commit=self.asset_set_commit,
                evaluator_version=self.evaluator_version,
            )
        )

    def run_batch(
        self,
        tasks: Iterable[dict[str, Any]],
        disabled: frozenset[str] = frozenset(),
        seed0: int = 0,
        explore_propensity: float = 0.0,
    ) -> list[RunResult]:
        return [
            self.run(task, disabled=disabled, seed=seed0 + i, explore_propensity=explore_propensity)
            for i, task in enumerate(tasks)
        ]
