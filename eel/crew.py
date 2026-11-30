"""四层角色（V2）：监管 / 拆解 / 执行 / 校验。

| 层 | 职责 | 不能做什么 |
|---|---|---|
| **监管** | 拉起并管理下面三层；和用户交互；把需求**落成产物** | 不亲自执行任务 |
| **拆解** | 执行前把任务拆成子模块，避免超出单次上下文 | 不判断做没做成 |
| **执行** | 临时拉起，只做**一个**子模块，只读它声明的输入 | 不读别人的记忆，不自我验收 |
| **校验** | 每次执行后做对抗校验，产出**具体反例** | 不做通过/不通过的裁决 |

两条设计要点：

1. **上下文走磁盘**：执行层拿到的是「子模块声明 + 上游产物引用」，不是对话历史。
   这既控制了上下文，也让"执行层之间"可以互相接力而不共享内存。
2. **裁决不在这里**：校验层产出反例，是否据此改变状态由确定性代码决定（C10）。
   监管层负责把反例落盘并升级给人，而不是自己拍板。

真实实现里这四层都是 subagent；这里给出协议 + 确定性替身，
保证接线与留痕可以单测，接模型时只换 `run` 的实现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .subgraph import MergeError, Subgraph, merge
from .workspace import Artifact, Workspace

SUPERVISOR = "supervisor"
DECOMPOSER = "decomposer"
EXECUTOR = "executor"
VERIFIER = "verifier"


# ---------------------------------------------------------------------------
# 协议
# ---------------------------------------------------------------------------


class Subagent(Protocol):
    name: str

    def run(self, role: str, task: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class Requirement:
    """监管层落下的需求。它是整条追溯链的起点。"""

    task_class: str
    goal: str
    acceptance: str
    constraints: list[str] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        return {"task_class": self.task_class, "goal": self.goal,
                "acceptance": self.acceptance, "constraints": list(self.constraints)}


@dataclass
class Submodule:
    """拆解层的产物：一个可在单次上下文里做完的子模块。"""

    id: str
    goal: str
    inputs: list[str] = field(default_factory=list)     # 需要哪些上游产物
    outputs: list[str] = field(default_factory=list)    # 应当产出的产物名
    acceptance: str = ""

    def to_payload(self) -> dict[str, Any]:
        return {"id": self.id, "goal": self.goal, "inputs": list(self.inputs),
                "outputs": list(self.outputs), "acceptance": self.acceptance}

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> "Submodule":
        return cls(id=str(raw["id"]), goal=str(raw.get("goal", "")),
                   inputs=list(raw.get("inputs") or []),
                   outputs=list(raw.get("outputs") or []),
                   acceptance=str(raw.get("acceptance", "")))


@dataclass
class Verdict:
    """校验层的产出。`findings` 是具体反例，不是评分。"""

    module: str
    breaks: bool
    findings: list[str] = field(default_factory=list)
    severity: str = "info"

    def describe(self) -> str:
        if not self.breaks:
            return f"{self.module}: 未找到反例"
        return f"{self.module}: [{self.severity}] " + "；".join(self.findings)


# ---------------------------------------------------------------------------
# 监管层：唯一的控制流主人
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    task_class: str
    status: str                       # done / refused / failed / abandoned
    modules: int = 0
    executed: int = 0
    blocked: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        return (f"{self.status}  子模块 {self.executed}/{self.modules}"
                + (f"  阻断 {len(self.blocked)} 个" if self.blocked else ""))


class Supervisor:
    """拉起三层、按序执行、把每阶段产物落盘、把反例升级给人。"""

    def __init__(self, workspace: Workspace,
                 decomposer: Subagent, executor: Subagent, verifier: Subagent,
                 *, stop_on_block: bool = True,
                 verify_graph: Callable[[Any, dict], tuple[bool, list[str]]] | None = None,
                 commit_graph: Callable[[Any, dict], str] | None = None) -> None:
        self.ws = workspace
        self.decomposer = decomposer
        self.executor = executor
        self.verifier = verifier
        self.stop_on_block = stop_on_block
        # 合并出来的图只是**候选**：过不了验收就不许进资产库。
        # 没有验收器时默认 unverified（不入库），而不是默认 accept。
        self.verify_graph = verify_graph
        self.commit_graph = commit_graph

    # ---- 主流程 ----
    def run(self, req: Requirement, req_name: str = "0001") -> Outcome:
        # 1) 需求先落盘：这是追溯链的起点，后续任何产物都能追回这一条
        req_art = self.ws.put("req", req_name, req.to_payload(),
                              producer=SUPERVISOR)

        # 2) 拆解：产出可单次完成的子模块
        plan = self.decomposer.run(DECOMPOSER, {
            "requirement": req_art.payload, "requirement_ref": req_art.ref})
        modules = [Submodule.from_payload(m) for m in plan.get("modules") or []]
        if not modules:
            self.ws.put("plan", req_name, {"modules": [], "reason": plan.get("why", "")},
                        producer=DECOMPOSER, inputs=[req_art.ref])
            return Outcome(req.task_class, "refused", detail={"why": plan.get("why")})

        plan_art = self.ws.put("plan", req_name,
                               {"modules": [m.to_payload() for m in modules]},
                               producer=DECOMPOSER, inputs=[req_art.ref])

        outcome = Outcome(req.task_class, "done", modules=len(modules))
        subgraphs: list[Subgraph] = []
        for module in modules:
            # 3) 执行：拉起的这一层只看【子模块声明 + 上游产物】，
            #    不继承别的执行者的上下文——这是上下文控制的关键
            context = {ref: self.ws.get(ref).payload for ref in module.inputs}
            produced = self.executor.run(EXECUTOR, {
                "module": module.to_payload(),
                "context": context,               # 只给声明的输入
                "plan_ref": plan_art.ref,
            })
            if not produced.get("ok", True):
                self.ws.put("run", module.id,
                            {"ok": False, "why": produced.get("why", "")},
                            producer=EXECUTOR, inputs=[plan_art.ref, *module.inputs])
                outcome.status = "failed"
                outcome.blocked.append(module.id)
                if self.stop_on_block:
                    break
                continue

            # 执行层必须交回**自己的子图**。没有子图 = 这次执行学不到东西，
            # 流元模型会缺一块——所以直接判失败，而不是"先记下、以后补"。
            raw_sub = produced.get("subgraph")
            if not raw_sub:
                self.ws.put("run", module.id,
                            {"ok": False,
                             "why": "执行层没有交回子图，流元模型会缺一块"},
                            producer=EXECUTOR,
                            inputs=[plan_art.ref, *module.inputs])
                outcome.status = "failed"
                outcome.blocked.append(module.id)
                outcome.detail["missing_subgraph"] = module.id
                if self.stop_on_block:
                    break
                continue

            run_art = self.ws.put("run", module.id,
                                  {"ok": True, "result": produced.get("result") or {},
                                   "subgraph": raw_sub},
                                  producer=EXECUTOR,
                                  inputs=[plan_art.ref, *module.inputs])
            subgraphs.append(Subgraph.from_dict(raw_sub))
            outcome.executed += 1

            # 4) 校验：对抗式，产出具体反例
            check = self.verifier.run(VERIFIER, {
                "module": module.to_payload(),
                "artifact": run_art.payload,
                "acceptance": module.acceptance,
            })
            verdict = Verdict(module=module.id,
                              breaks=bool(check.get("breaks")),
                              findings=list(check.get("findings") or []),
                              severity=str(check.get("severity") or "info"))
            self.ws.put("check", module.id,
                        {"breaks": verdict.breaks, "findings": verdict.findings,
                         "severity": verdict.severity},
                        producer=VERIFIER, inputs=[run_art.ref])

            # 反例只升级，不擅自改写状态（裁决在确定性代码里）
            if verdict.breaks:
                self.ws.put("escalate", module.id,
                            {"reason": verdict.describe()},
                            producer=SUPERVISOR, inputs=[f"check/{module.id}"])
                outcome.blocked.append(module.id)
                outcome.detail.setdefault("escalations", []).append(verdict.describe())
                if self.stop_on_block and verdict.severity == "block":
                    outcome.status = "abandoned"
                    break

        outcome.detail["workspace"] = self.ws.describe()
        outcome.detail["subgraphs"] = len(subgraphs)

        # 合并子图 → 全局流元模型。合不成立就如实记录并降级，
        # 不能"看起来成功"却留下一张拼不起来的图。
        if subgraphs:
            route_id = f"route.{req.task_class}"
            try:
                assets, report = merge(subgraphs, route_id=route_id,
                                       task_class=req.task_class,
                                       order_hint=[m.id for m in modules])
            except MergeError as exc:
                self.ws.put("graph-fail", req_name, {"error": str(exc)},
                            producer=SUPERVISOR, inputs=[plan_art.ref])
                outcome.status = "abandoned"
                outcome.detail["merge_error"] = str(exc)
            else:
                # 候选路线：先验收，再决定能不能入库
                verdict = "unverified"
                reasons: list[str] = []
                commit = ""
                if self.verify_graph is not None:
                    ok, reasons = self.verify_graph(assets, req.to_payload())
                    verdict = "accept" if ok else "reject"
                record = {"route": route_id,
                          "flows": len(assets.assets) - 1,
                          "order": report.order,
                          "provenance": report.provenance,
                          "summary": report.describe(),
                          "verdict": verdict,
                          "reasons": list(reasons)}
                if verdict == "accept" and self.commit_graph is not None:
                    commit = self.commit_graph(assets, req.to_payload())
                    record["commit"] = commit
                self.ws.put("graph", req_name, record,
                            producer=SUPERVISOR, inputs=[plan_art.ref])
                outcome.detail["graph"] = report.describe()
                outcome.detail["graph_verdict"] = verdict
                if verdict == "reject":
                    self.ws.put("graph-reject", req_name,
                                {"reasons": list(reasons)},
                                producer=SUPERVISOR, inputs=[f"graph/{req_name}"])
        return outcome


# ---------------------------------------------------------------------------
# 确定性替身：先把接线跑通
# ---------------------------------------------------------------------------


@dataclass
class RuleSubagent:
    """一个替身同时扮四层。真接模型时按角色换掉 `run` 的分支即可。"""

    name: str = "rule-troupe"

    def run(self, role: str, task: dict[str, Any]) -> dict[str, Any]:
        if role == DECOMPOSER:
            req = task.get("requirement") or {}
            goal = str(req.get("goal") or "")
            # 拆成三步：先读数据、再算、最后出产物——每步都在单次上下文内
            return {"modules": [
                {"id": "m1", "goal": f"读取输入（{goal}）", "inputs": [],
                 "outputs": ["raw"], "acceptance": "有数据"},
                {"id": "m2", "goal": "清洗与聚合", "inputs": ["run/m1"],
                 "outputs": ["summary"], "acceptance": "汇总非空"},
                {"id": "m3", "goal": "产出交付物", "inputs": ["run/m2"],
                 "outputs": ["report"], "acceptance": "产物存在"},
            ]}

        if role == EXECUTOR:
            module = task.get("module") or {}
            context = task.get("context") or {}
            mid = module.get("id")
            # 只依据声明拿到的上下文做事，不假设别的东西存在
            if mid == "m2" and not context.get("run/m1"):
                return {"ok": False, "why": "缺少 m1 产物"}
            # 替身只用**结构性**工具名——框架里不该出现具体领域工具
            plans = {
                "m1": {"inputs": [], "outputs": ["raw"],
                       "steps": [{"id": "read", "tool": "read_input",
                                  "reads": ["workdir"], "writes": ["raw"],
                                  "claim": "没有源数据就没有后续"}]},
                "m2": {"inputs": ["raw"], "outputs": ["summary"],
                       "steps": [{"id": "transform", "tool": "transform",
                                  "reads": ["raw"], "writes": ["summary"],
                                  "claim": "中间结果是交付物的一部分"}]},
                "m3": {"inputs": ["summary"], "outputs": ["report"],
                       "steps": [{"id": "write", "tool": "write_output",
                                  "reads": ["summary"], "writes": ["report"],
                                  "claim": "没有产物就不算交付"}]},
            }
            plan = plans.get(mid, {"inputs": [], "outputs": [],
                                   "steps": []})
            return {"ok": True,
                    "result": {"module": mid, "saw": sorted(context)},
                    "subgraph": {"agent": self.name, "module": mid, **plan}}

        if role == VERIFIER:
            module = task.get("module") or {}
            art = task.get("artifact") or {}
            if module.get("id") == "m3" and not (art.get("result") or {}).get("module"):
                return {"breaks": True, "severity": "block",
                        "findings": ["交付物为空"]}
            return {"breaks": False}

        return {}
