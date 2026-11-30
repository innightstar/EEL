"""软连接闭环：简报 → Agent 选 → 硬层裁决。

演示的就是那个分工：
- Agent 只读**简报**（几行），决定试哪个选项；
- 硬层照旧用配对比较 + 基准对照裁决，接受或拒绝；
- 被拒的理由回到简报里，Agent 不该原样重提。

Agent 这一版是确定性的 `RuleFeedback`（这里没有模型可调）。接真模型时，
只需换掉 `propose` 的实现，硬层一个字都不改——这才是"软连接"的意思。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_big_evolution as big  # noqa: E402
from checks.xlsx_pro import score  # noqa: E402
from eel.brief import Option, build as build_brief  # noqa: E402
from eel.feedback import RuleFeedback  # noqa: E402
from eel.intake import ACCEPT, adjudicate, record, validate_proposal  # noqa: E402
from eel.mutate import MERGE, apply, propose as propose_mutations  # noqa: E402
from eel.spec import compile_spec  # noqa: E402

LEDGER = ROOT / "reports" / "soft-loop.jsonl"
ROUNDS = 8


def measure(assets):
    """回传 (质量, 均面积, 差异说明)。质量用与基准一致的档位分。"""
    passed = 0.0
    area_total = 0.0
    notes: list[str] = []
    datasets = ("clean", "messy")
    for dataset in datasets:
        task = big.task_for(dataset)
        res = big.run(assets, task, 0)
        got, why = score(Path(task["state"]["workdir"]))
        passed += got
        area_total += res.area
        if got < 1.0:
            notes.append(f"{dataset}: {why}")
    return passed / len(datasets), area_total / len(datasets), notes


def options_for(assets) -> list[Option]:
    opts: list[Option] = []
    route = assets[assets.roots[0]]
    if not any("write-pro" in c for c in route.children):
        opts.append(Option("plan-pro", "补齐 join / 品类 / 四页输出"))
    for i, cand in enumerate(propose_mutations(assets, [], include_exploratory=True)):
        if cand.kind == MERGE:
            opts.append(Option(f"compress-{i}", cand.rationale[:40]))
    return opts


def proposal_for(assets, option_id: str):
    """把选项 id 变成一条真候选。构造只在选中时做，省时间。"""
    if option_id == "plan-pro":
        return big.plan_proposal(assets)
    if option_id.startswith("compress-"):
        for i, cand in enumerate(propose_mutations(assets, [], include_exploratory=True)):
            if cand.kind == MERGE and f"compress-{i}" == option_id:
                from eel.intake import HUMAN, Proposal

                return Proposal(id=option_id, author=HUMAN, kind="compress",
                                rationale=cand.rationale,
                                assets=apply(assets, cand))
    return None


def main() -> None:
    # `--rpc` 时把反馈 Agent 放到进程外：循环代码一行不改，只换一个代理对象。
    if "--rpc" in sys.argv:
        from eel.feedback import RuleFeedback as _Rule
        from eel.rpc import RpcFeedback, Server

        server = Server(_Rule()).start()
        agent = RpcFeedback(server.host, server.port)
        print(f"[RPC] 反馈服务在 {server.host}:{server.port}")
    elif "--model" in sys.argv:
        from integrations.deepseek import make_caller

        from eel.feedback import ModelFeedback

        caller = make_caller()
        agent = ModelFeedback(caller)
        server = None
        print(f"[模型] {caller.model} @ {caller.base_url}")
    else:
        server = None
        agent = RuleFeedback()
    current = compile_spec(big.SPEC)
    rejects: list[dict] = []

    print("=" * 80)
    print("软连接闭环（简报 → Agent → 硬层裁决）")
    print("=" * 80)
    for r in range(0, ROUNDS + 1):
        quality, area, notes = measure(current)
        route = current[current.roots[0]].children
        brief = build_brief("big-report", quality, gaps=notes, area=area,
                            steps=len(route),
                            route=[c.split(".")[-1] for c in route],
                            rejects=rejects,
                            options=options_for(current),
                            budget={"round": r, "compress": quality >= 1.0})

        decision = agent.propose(brief)
        print(f"\nround {r}  质量 {quality:.2f}  面积 {area:.1f}  步 {len(route)}")
        print(f"  简报摘要：{len(brief.golden_gaps)} 条差异、"
              f"{len(brief.options)} 个选项、{len(rejects)} 条被拒")
        print(f"  Agent：{decision.choice or '（不选）'}  ← {decision.why}")

        if decision.choice is None:
            print(f"  → 停止（escalate={decision.escalate}）")
            break

        prop = proposal_for(current, decision.choice)
        if prop is None:
            print("  → 选项无法构造成候选（接口问题）")
            break

        problems = validate_proposal(current, prop)
        if problems:
            print(f"  → 结构不合法：{problems[0]}")
            rejects.append({"id": decision.choice, "why": problems[0]})
            continue

        result = adjudicate(current, prop,
                            [big.task_for("clean"), big.task_for("messy")],
                            big.run, big.verify, big.prepare)
        record(result, LEDGER)
        print(f"  → 硬层裁决：{result.verdict}  质量 {result.quality[0]:.2f}→"
              f"{result.quality[1]:.2f}  面积 {result.area[0]:.1f}→{result.area[1]:.1f}")
        if result.verdict == ACCEPT:
            current = prop.assets
            rejects.clear()
        else:
            rejects.append({"id": decision.choice, "why": "；".join(result.reasons)[:60]})

    if server is not None:
        server.stop()
        if hasattr(agent, "close"):
            agent.close()
    if "--model" in sys.argv and hasattr(agent, "_call"):
        print(f"[模型] {agent._call.stats.describe()}")

    quality, area, _ = measure(current)
    print()
    print("=" * 80)
    print(f"最终：质量 {quality:.2f}  均面积 {area:.1f}  "
          f"步数 {len(current[current.roots[0]].children)}")


if __name__ == "__main__":
    main()
