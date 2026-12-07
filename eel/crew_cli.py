"""四层角色的**强制协议**（命令行版）。

## 为什么需要这个

`eel/crew.py` 里的四层角色是 Python 类，靠注入 callable 工作。但在 DSH 里，
拉起 subagent 只能通过 `subagent` 工具——**脚本调不到**。于是三条路径之间没有桥，
主 Agent 就自己把活干完了：一次 323 步、一个上下文、没有拆解、没有校验。

所以强制点必须落在**产物**上，而不是落在类上：

| 命令 | 谁执行 | 强制什么 |
|---|---|---|
| `plan` | 监管层（主 agent） | 先有子模块清单才能开工；每块必须有输入、输出、验收判据 |
| `submit` | 执行层（subagent） | **agent 名不能等于监管层**——主 agent 不许冒充执行层 |
| `check` | 校验层（另一个 subagent） | 每块执行后必须有对抗结论；校验者不能是执行者 |
| `merge` | 监管层 | 合并 + 结构校验；合并产物是**候选**，不自动入库 |
| `show` | 任何人 | 追溯：需求 → 计划 → 执行 → 校验 |

产物全落在 `Workspace`（磁盘）。这是"上下文走磁盘"的具体形态：
执行层只拿到自己声明的输入，不需要看见别人的上下文。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .crew import Requirement, Submodule
from .subgraph import MergeError, Subgraph, merge
from .workspace import Workspace

SUPERVISOR = "supervisor"
DEFAULT_WS = "runs/crew"


class ProtocolError(Exception):
    """违反协议。消息要说"谁、少了什么、该怎么补"。"""


def _load(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _ws(path: str | None) -> Workspace:
    return Workspace(path or DEFAULT_WS)


# ---------------------------------------------------------------- plan
def cmd_plan(args) -> int:
    """监管层：落需求 + 落计划。计划必须来自主 agent（它是拆解者）。"""
    ws = _ws(args.workspace)
    req_raw = _load(args.req)
    req = Requirement(task_class=str(req_raw.get("task_class") or "unknown"),
                      goal=str(req_raw.get("goal") or ""),
                      acceptance=str(req_raw.get("acceptance") or ""),
                      constraints=list(req_raw.get("constraints") or []))
    req_art = ws.put("req", args.name, req.to_payload(), producer=SUPERVISOR)

    plan_raw = _load(args.plan)
    modules = [Submodule.from_payload(m) for m in plan_raw.get("modules") or []]
    if not modules:
        raise ProtocolError(
            "计划里没有子模块。四层协议的入口就是拆解——"
            "空计划意味着主 agent 打算自己干，这是不允许的")
    for m in modules:
        if not m.acceptance:
            raise ProtocolError(f"子模块 {m.id} 没有验收判据：执行层会不知道做到什么算完")
        if not (m.outputs or m.inputs):
            raise ProtocolError(f"子模块 {m.id} 既没声明输入也没声明输出：无法交接")

    plan_art = ws.put("plan", args.name,
                      {"modules": [m.to_payload() for m in modules]},
                      producer=SUPERVISOR, inputs=[req_art.ref])

    print(f"计划已落盘：{plan_art.ref}（{len(modules)} 块）")
    print("\n逐块派发简报（复制给 subagent，**只给它声明的输入**）：")
    for m in modules:
        # 计划阶段不能去 get 输入：它们可能还没被产出（上一个子模块的 run/*）。
        # 只解析"已经存在"的，其余标成待产出——不然计划一提交就崩。
        ctx, pending = {}, []
        for ref in m.inputs:
            if "/" not in ref:
                continue
            try:
                ctx[ref] = ws.get(ref).payload
            except KeyError:
                pending.append(ref)
        print(f"\n--- {m.id} ---")
        print(f"目标：{m.goal}")
        print(f"输入：{m.inputs or '（无）'}"
              + (f"（待产出：{pending}）" if pending else ""))
        print(f"输出：{m.outputs}")
        print(f"验收：{m.acceptance}")
        if ctx:
            print(f"输入内容：{json.dumps(ctx, ensure_ascii=False)[:300]}")
    return 0


# ---------------------------------------------------------------- submit
def cmd_submit(args) -> int:
    """执行层：交回产物 + 自己的子图。主 agent 不许冒充执行层。"""
    ws = _ws(args.workspace)
    if args.agent.strip().lower() == SUPERVISOR:
        raise ProtocolError(
            "agent 名不能是 supervisor：主 agent 不许冒充执行层。"
            "请用 subagent 工具真正拉起一个执行者，并把它的名字填进来")
    plan = ws.get(f"plan/{args.req}")
    known = {m["id"] for m in plan.payload["modules"]}
    if args.module not in known:
        raise ProtocolError(f"计划里没有子模块 {args.module}；已知：{sorted(known)}")

    payload = _load(args.graph)
    sub = Subgraph.from_dict({"agent": args.agent, "module": args.module,
                              **payload})
    if not sub.steps:
        raise ProtocolError(
            f"子模块 {args.module} 交回的子图没有步骤——"
            f"这次执行学不到东西，流元模型会缺一块（C18）")
    # 单块自校验：reads 必须来自 external / 计划声明的本块输入 / 本块先前的写。
    # 不能在这里做全局 merge——上游句柄要等别的子模块交回后才存在。
    modules = plan.payload["modules"]
    index = next(i for i, m in enumerate(modules) if m["id"] == args.module)
    # 允许集 = 本块声明的输入（可能是产物引用）+ 上游各块声明的输出（句柄）。
    # 这两者是不同命名空间：inputs 指产物（run/m1），outputs 指句柄（nouns）。
    upstream = set()
    for earlier in modules[:index]:
        upstream.update(earlier.get("outputs") or [])
    _local_check(sub, allowed=set(modules[index].get("inputs") or []) | upstream)

    run_art = ws.put("run", args.module,
                     {"ok": True, "result": payload.get("result") or {},
                      "subgraph": sub.to_dict()},
                     producer=args.agent, inputs=[plan.ref])
    print(f"已接收 {args.module}（执行者 {args.agent}）：{run_art.ref}")
    print(f"  {len(sub.steps)} 步，产出句柄 {sorted(sub.writes())}")
    return 0


def _local_check(sub: Subgraph, allowed: set[str]) -> None:
    """单块内的数据流校验。跨块的由 `merge` 负责。"""
    from .subgraph import EXTERNAL

    available = set(EXTERNAL) | set(allowed)
    produced: dict[str, str] = {}
    for step in sub.steps:
        for handle in step.reads:
            if handle not in available and handle not in produced:
                raise ProtocolError(
                    f"子图 {sub.module} 的步骤 {step.id} 读取 {handle!r}，"
                    f"既不是 external，也不在本块声明的输入 {sorted(allowed)} 里，"
                    f"也不是本块先前产出的")
        for handle in step.writes:
            owner = produced.get(handle)
            if owner and owner != step.id:
                raise ProtocolError(
                    f"句柄 {handle!r} 被本块两个步骤同时写：{owner} 与 {step.id}")
            produced[handle] = step.id


# ---------------------------------------------------------------- check
def cmd_check(args) -> int:
    """校验层：给对抗结论。校验者不能是执行者。"""
    ws = _ws(args.workspace)
    run = ws.get(f"run/{args.module}")
    if args.agent.strip().lower() in (run.producer.lower(), SUPERVISOR):
        raise ProtocolError(
            f"校验者不能是执行者（{run.producer}）或监管层——"
            f"自己验自己等于没验")
    findings = _load(args.findings)
    breaks = bool(findings.get("breaks"))
    ws.put("check", args.module,
           {"breaks": breaks,
            "findings": list(findings.get("findings") or []),
            "severity": str(findings.get("severity") or "info")},
           producer=args.agent, inputs=[run.ref])
    print(f"已记录 {args.module} 的校验结论（{args.agent}）："
          f"{'发现反例' if breaks else '未找到反例'}")
    return 0


# ---------------------------------------------------------------- merge
def cmd_merge(args) -> int:
    """监管层：合并子图。产物是**候选**，不自动入库（C19）。"""
    ws = _ws(args.workspace)
    plan = ws.get(f"plan/{args.req}")
    task_class = str(plan.payload.get("task_class") or "unknown")
    subs = []
    missing = []
    for m in plan.payload["modules"]:
        try:
            run = ws.get(f"run/{m['id']}")
        except KeyError:
            missing.append(m["id"])
            continue
        subs.append(Subgraph.from_dict(run.payload["subgraph"]))
    if missing:
        raise ProtocolError(
            f"这些子模块没有执行记录：{missing}。"
            f"协议要求每块都由执行层交回子图，缺一块就合不成完整路线")

    try:
        assets, report = merge(subs, route_id=f"route.{args.req}",
                               task_class=task_class,
                               order_hint=[m["id"] for m in plan.payload["modules"]])
    except MergeError as exc:
        ws.put("graph-fail", args.req, {"error": str(exc)}, producer=SUPERVISOR)
        raise ProtocolError(f"合并失败：{exc}") from exc

    unchecked = [m["id"] for m in plan.payload["modules"]
                 if not _has(ws, f"check/{m['id']}")]
    art = ws.put("graph", args.req,
                 {"route": f"route.{args.req}", "flows": len(assets.assets) - 1,
                  "order": report.order, "provenance": report.provenance,
                  "summary": report.describe(),
                  "verdict": "unverified" if unchecked else "ready-for-review",
                  "unchecked": unchecked},
                 producer=SUPERVISOR, inputs=[plan.ref])
    print(f"合并完成：{art.ref}")
    print(f"  {report.describe()}")
    print(f"  判定：{'未完成校验：' + str(unchecked) if unchecked else '可提交验收'}")
    print("  注意：这是**候选路线**，入库前还要过验收（C19）")
    return 0


def _has(ws: Workspace, ref: str) -> bool:
    try:
        ws.get(ref)
        return True
    except KeyError:
        return False


# ---------------------------------------------------------------- show
def cmd_show(args) -> int:
    ws = _ws(args.workspace)
    print(f"产物：{ws.describe()}")
    for ref in ws.refs():
        art = ws.get(ref)
        print(f"  {ref:16s} ← {art.producer:12s} 输入: {','.join(art.inputs) or '（无）'}")
    try:
        print("\n追溯：")
        for art in ws.lineage(f"graph/{args.req}"):
            print(f"  {art.ref:16s} {art.producer}")
    except KeyError:
        print("\n（还没有 graph，无法追溯）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eel.crew_cli",
                                     description="四层角色强制协议")
    parser.add_argument("--workspace", default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="监管层：落需求与计划")
    p.add_argument("--req", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--name", default="0001")
    p.set_defaults(fn=cmd_plan)

    s = sub.add_parser("submit", help="执行层：交回产物与子图")
    s.add_argument("--req", default="0001")
    s.add_argument("--module", required=True)
    s.add_argument("--agent", required=True)
    s.add_argument("--graph", required=True)
    s.set_defaults(fn=cmd_submit)

    c = sub.add_parser("check", help="校验层：记录对抗结论")
    c.add_argument("--module", required=True)
    c.add_argument("--agent", required=True)
    c.add_argument("--findings", required=True)
    c.set_defaults(fn=cmd_check)

    m = sub.add_parser("merge", help="监管层：合并子图")
    m.add_argument("--req", default="0001")
    m.set_defaults(fn=cmd_merge)

    sh = sub.add_parser("show", help="查看产物与追溯")
    sh.add_argument("--req", default="0001")
    sh.set_defaults(fn=cmd_show)

    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except ProtocolError as exc:
        print(f"协议不符：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
