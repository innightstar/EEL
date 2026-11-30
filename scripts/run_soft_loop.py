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
from eel.trace import read_trace  # noqa: E402

LEDGER = ROOT / "reports" / "soft-loop.jsonl"
ROUNDS = 8


def per_asset_area(trace_path) -> dict[str, float]:
    """从 trace 里按资产归集上下文面积。这是给选项写"省多少"的真实依据。"""
    out: dict[str, float] = {}
    try:
        records = read_trace(trace_path)
    except Exception:
        return out
    for rec in records:
        aid = getattr(rec, "asset_id", None)
        if not aid:
            continue
        out[aid] = out.get(aid, 0.0) + float(getattr(rec, "context_tokens", 0) or 0)
    return out


def measure(assets):
    """回传 (质量, 均面积, 差异说明, 每资产面积)。"""
    passed = 0.0
    area_total = 0.0
    notes: list[str] = []
    assets_area: dict[str, float] = {}
    datasets = ("clean", "messy")
    for dataset in datasets:
        task = big.task_for(dataset)
        res = big.run(assets, task, 0)
        got, why = score(Path(task["state"]["workdir"]))
        passed += got
        area_total += res.area
        for aid, value in per_asset_area(res.trace_path).items():
            assets_area[aid] = assets_area.get(aid, 0.0) + value / len(datasets)
        if got < 1.0:
            notes.append(f"{dataset}: {why}")
    return passed / len(datasets), area_total / len(datasets), notes, assets_area


def options_for(assets, area_by_asset: dict[str, float]) -> list[Option]:
    """每个选项都要带**可比较的预期**，否则模型的"选择"只是按位置取第一个。

    实测：证据只放在 hotspots 里时，模型 6/6 稳定地选了**错**的那个；
    把数字写进 expected 后，6/6 稳定地选对。一致性一样，正确性相反。
    """
    opts: list[Option] = []
    route = assets[assets.roots[0]]
    steps = len(route.children)
    if not any("write-pro" in c for c in route.children):
        opts.append(Option(
            "plan-pro", "补齐缺失能力：join / 品类 / 四页输出",
            assets=["flow.big.join", "flow.big.agg-category", "flow.big.write-pro"],
            steps_before=steps, steps_after=steps + 3,
            delta_area=None, delta_quality=+1.00,
            provenance="基准差异指出的缺口（缺 join 列 / 品类 / 区域）",
        ))
    total_area = sum(area_by_asset.values()) or 1.0
    for i, cand in enumerate(propose_mutations(assets, [], include_exploratory=True)):
        if cand.kind != MERGE:
            continue
        after = len(cand.asset.children) if cand.asset is not None else steps
        merged_away = [c for c in route.children
                       if c not in (cand.asset.children if cand.asset else [])]
        saved_area = sum(area_by_asset.get(c, 0.0) for c in merged_away)
        share = saved_area / total_area if total_area else 0.0
        opts.append(Option(
            f"compress-{i}", cand.rationale[:60],
            assets=merged_away,
            steps_before=steps, steps_after=after,
            delta_area=-saved_area, delta_quality=0.0,
            # 合并本身无法用现有变异集拆回，但这是**提案**不是承诺：
            # 硬层会先测质量再决定是否接受，所以这里不标"不可逆"。
            provenance=f"合并 {len(merged_away)} 条流；占当前面积 {share:.0%}",
        ))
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
        quality, area, notes, assets_area = measure(current)
        route = current[current.roots[0]].children
        brief = build_brief("big-report", quality, gaps=notes, area=area,
                            steps=len(route),
                            route=[c.split(".")[-1] for c in route],
                            rejects=rejects,
                            options=options_for(current, assets_area),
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

    quality, area, _, _ = measure(current)
    print()
    print("=" * 80)
    print(f"最终：质量 {quality:.2f}  均面积 {area:.1f}  "
          f"步数 {len(current[current.roots[0]].children)}")


if __name__ == "__main__":
    main()
