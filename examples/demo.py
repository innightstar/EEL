"""Demo：把 M0–M1 的承重结论跑出来。

运行： python examples/demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:  # Windows 控制台默认 GBK，中文会乱码
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from eel.ablation import (  # noqa: E402
    dead_asset_sweep,
    noise_floor,
    paired_ablation,
    summarize,
    verdict,
)
from eel.closure import ablation_unit, call_closure, closure_gap_report, effect_closure  # noqa: E402
from eel.graph import advisories_report, build_graph, integrity_report, orphan_assets  # noqa: E402
from eel.admission import gate, replace_asset  # noqa: E402
from eel.adversary import (  # noqa: E402
    apply_suggestions,
    counterexamples,
    heldout_from,
    summary as adversary_summary,
)
from eel.artifact import ArtifactStore, verify_acceptance  # noqa: E402
from eel.cost import value_tokens  # noqa: E402
from eel.distill import candidates, distill  # noqa: E402
from eel.conflicts import check as check_conflicts, review_queue, stale_knowledge  # noqa: E402
from eel.eval_adapters import ServeSubject  # noqa: E402
from eel.evalkit import (  # noqa: E402
    CallableSubject,
    Check,
    Dimension,
    EvalTask,
    PluginRegistry,
    audit as run_audit,
    run_suite as run_eval_suite,
    standard_canaries,
)
from eel.lifecycle import Lifecycle  # noqa: E402
from eel.ledger import ReuseLedger  # noqa: E402
from eel.manifest import compile_agentset  # noqa: E402
from eel.model import Asset  # noqa: E402
from eel.serve import ServeRunner  # noqa: E402
from eel.specialize import compile_ready, plan, report_text  # noqa: E402
from eel.task import TaskContract  # noqa: E402
from eel.reopen import candidates as reopen_candidates, queue_text as reopen_queue_text  # noqa: E402
from eel.runner import ExploreAgent, Runner  # noqa: E402
from eel.reuse import (  # noqa: E402
    binding_report,
    describe,
    reuse_ledger,
    single_context,
    transferable,
)
from eel.store import AssetStore  # noqa: E402
from eel.tools import StepOutcome, demo_toolbox  # noqa: E402
from eel.trace import read_trace  # noqa: E402


RUN_DIR = ROOT / "runs"

TASK_A = {
    "id": "task-a",
    "task_class": "dep-repair",
    "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"},
}
TASK_B = {
    "id": "task-b",
    "task_class": "cache-repair",
    "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"},
}
TASK_C = {
    "id": "task-c",
    "task_class": "conflict-repair",
    "state": {"repo": "demo", "build": "broken", "cause": "dep_conflict"},
}


def hr(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def main() -> None:
    store = AssetStore(ROOT)
    store.init()
    assets = store.load()
    commit = store.asset_commit_fingerprint()

    hr("1. 资产集与引用完整性")
    print(f"资产数: {len(assets)}  内部资产: {len(assets.internal())}  泛用: {len(assets.knowledge())}")
    problems = integrity_report(assets)
    print("完整性门禁:", "通过" if not problems else f"{len(problems)} 个问题")
    for p in problems:
        print("  -", p)
    print("孤儿资产:", orphan_assets(assets) or "无")
    advisories = advisories_report(assets)
    print(f"质量提示 (advisories): {len(advisories)} 条 —— 不是错误，但会让资产无法被验证")
    for a in advisories:
        print("  -", a)

    graph = build_graph(assets)
    print(f"图: {len(graph.nodes)} 节点, invokes={len(graph.edges_of('invokes'))}, "
          f"affects={len(graph.edges_of('affects'))}")

    hr("2. 调用闭包 vs 效应闭包（R1：闭环闭的是控制，不是状态）")
    for aid in ("flow.install", "flow.rebuild"):
        print(f"{aid}")
        print(f"  调用闭包 (谁被它触发)      : {sorted(call_closure(graph, aid)) or '(none)'}")
        print(f"  效应闭包 (谁消费它的输出)  : {sorted(effect_closure(graph, aid)) or '(none)'}")
        print(f"  → {closure_gap_report(graph, aid)}")
    print()
    print("  注意 flow.tests 在 flow.install 的效应闭包里，却不在调用闭包里。")
    print("  如果按调用闭包做消融，会以为删掉 install 只影响它自己，而实际上")
    print("  rebuild / tests 会静默地读旧 build 值——差分是错的，且不报错。")

    hr("2.5 why / expects：资产从「声明」变成可验证的 {P} flow {Q}")
    tests_asset = assets["flow.tests"]
    print(f"flow.tests.why.claim      : {tests_asset.why.claim}")
    print(f"flow.tests.why.hypothesis : {tests_asset.why.hypothesis}")
    print(f"flow.tests.why.evidence   : {tests_asset.why.evidence}")
    print(f"flow.tests.expects (Q) : {tests_asset.expects}")
    print(f"flow.tests.reads/writes: {tests_asset.reads} / {tests_asset.writes}")
    print()
    print(f"结构上的'带来了什么'：enables(flow.install) = {assets.enables('flow.install')}")
    print("  —— 这可以从 reads/writes 算出来，所以不存进资产（存了会漂移）。")
    print("     价值上的'带来了什么'（省几步）是**测量值**，存在 trace/消融层，")
    print("     按 (asset_id, version, model_version, asset_set_commit) 键存。")
    print("     写进资产 = 把当前模型的数值冻结成长期资产的一部分。")
    print()
    print("  为什么 Q 必须有：真实系统里最常见的失败是'工具报成功但什么都没变'")
    print("  （命令 exit 0、产物是旧的）。没有 Q，这种失败在 trace 里和成功一样。")
    lying = demo_toolbox()
    lying.register("install", lambda state, args: StepOutcome(ok=True, note="reported success"))
    liar = Runner(
        assets,
        lying,
        agent=ExploreAgent(waste_prob=0.0),
        run_dir=RUN_DIR / "lying",
        model_version="fake-1",
        asset_set_commit=commit,
    )
    liar_res = liar.run(TASK_A, seed=0, max_steps=6)
    print(f"  假成功实验: deviation={liar_res.deviation}  steps={liar_res.steps}  "
          f"success={liar_res.success}")
    for rec in read_trace(liar_res.trace_path):
        if rec.deviation and rec.postcondition_ok is False:
            print(f"    seq={rec.seq}  {rec.deviation_reason}")
            print(f"    postcondition_detail={rec.postcondition_detail}")
            break

    runner = Runner(
        assets,
        demo_toolbox(),
        agent=ExploreAgent(waste_prob=0.2),
        run_dir=RUN_DIR,
        model_version="fake-1",
        asset_set_commit=commit,
    )

    hr("3. 跑三个任务：两个干净命中，一个误进")
    for task in (TASK_A, TASK_B, TASK_C):
        res = runner.run(task, seed=0)
        print(f"{task['id']}  class={res.task_class}  cause={task['state']['cause']}")
        print(f"  命中路线: {res.route}")
        print(f"  成功={res.success}  步数={res.steps}  deviation={res.deviation}  "
              f"置信={res.confidence:.2f}")
        print(f"  命中资产: {res.used_assets}")
        print(f"  验证通过(后置条件成立): {res.validated}")
        print(f"  trace: {res.trace_path.relative_to(ROOT)}")

    print()
    print("  task-c 的 deviation 记录（误进的唯一可见痕迹）：")
    records = read_trace(sorted(RUN_DIR.glob("task-c-*.jsonl"))[-1])
    for rec in records:
        if rec.deviation:
            print(f"    seq={rec.seq} reason={rec.deviation_reason!r}")
            print(f"    entry_basis={rec.entry_basis}")
    print()
    print("  消融看不见误进的风险：trace 只记'命中该资产'，看起来是正常采用。")
    print("  所以 precondition 必须显式化，并把入口判定依据写进 trace。")

    hr("4. 噪声地板：空消融（什么都不删，重跑）")
    for task in (TASK_A, TASK_C):
        floor = noise_floor(runner, task, repeats=6)
        print(f"{task['id']}  {floor.describe()}")
        print(f"  步数分布均值={floor.summary.mean_steps:.2f}  成功率={floor.summary.success_rate:.2f}")
    print()
    print("  结论：路线全覆盖的任务噪声为 0；一旦发生探索，噪声就出现了。")
    print("  贡献估计只有在超过这个地板时才有意义——先测它，再谈任何 Δ。")

    hr("5. 配对消融（同 seed，只改目标资产）")
    # 测量纪律：消融跑必须关探索噪声。否则第 4 节那个噪声地板
    # 会直接吞掉 1 步量级的差异——这是流程问题，不是设计问题，最容易漏。
    measure = Runner(
        assets,
        demo_toolbox(),
        agent=ExploreAgent(waste_prob=0.0),
        run_dir=RUN_DIR / "measure",
        model_version="fake-1",
        asset_set_commit=commit,
    )
    cases = [
        (TASK_A, "flow.install", "承重资产：删掉后要回退到探索"),
        (TASK_A, "flow.tests", "边缘资产：删掉后探索会补上，几乎无差"),
        (TASK_C, "route.fix-generic", "过松的路线：误进，白走一步"),
    ]
    for task, aid, label in cases:
        floor = noise_floor(measure, task, repeats=6)
        pa = paired_ablation(measure, task, aid, repeats=6)
        action, reason = verdict(pa, floor)
        print(f"{aid} on {task['id']}  [{label}]")
        print(f"  质量 {pa.base.success_rate:.2f} → {pa.ablated.success_rate:.2f} | "
              f"面积 {pa.base.mean_area:.0f} → {pa.ablated.mean_area:.0f} "
              f"(Δ={pa.mean_delta_area:+.1f}) | "
              f"步数 {pa.base.mean_steps:.2f} → {pa.ablated.mean_steps:.2f}")
        print(f"  → {action}: {reason}")
    print()
    print("  本轮用 waste_prob=0 的 measure runner：消融跑关探索噪声，")
    print("  否则第 4 节的噪声地板会吞掉小量级的差异。")
    print("  成本口径是**上下文面积**（Σ 每步上下文长度），步数只是兜底代理。")
    print("  理由：3 步 × 8k 比 5 步 × 2k 更贵，但按步数看前者更优——")
    print("  步数会把'把全部背景一次注入'的假优化记成收益。")
    print("  判定仍是字典序：先看质量是否下降，再看成本。")

    hr("6. 零归因淘汰：死资产扫描（只需要 usage 计数）")
    batch = [TASK_A, TASK_B, TASK_C, TASK_A, TASK_B, TASK_C]
    results = runner.run_batch(batch, seed0=100)
    sweep = dead_asset_sweep(assets, results)
    print(f"批量 {len(batch)} 个任务，命中总步数 {sum(r.steps for r in results)}")
    print("  从未命中的流 :", sweep["unused_flows"] or "无")
    print("  从未匹配的路线:", sweep["never_matched_routes"] or "无")
    print()
    print("  这批判定不需要贡献估计、不需要权重网络、不需要消融——")
    print("  M0 一做完就能跑，是投入回报最高的一步。")
    print("  注意 flow.inspect 也出现在'未命中'里：它只在探索段被自发调用，")
    print("  而探索段不挂资产（asset_id=None）——这正是'探索段是待沉淀的原料'。")

    hr("7. 复用账本：解耦是被测出来的，不是被声明的")
    ledger = reuse_ledger(assets, results)
    print(describe(ledger))
    print()
    print("  origin = 它从哪个任务类来；validated_on = 后置条件在哪些类上真的成立；")
    print("  transfer = validated_on - {origin}，即跨类复用证据。")
    print()
    print("  cross-context :", transferable(assets, results))
    print("  single-context:", single_context(assets, results))
    print()
    print("  关键点：")
    print("  1. flow.rebuild / flow.tests 被 route.repair-cache 重新组合进 cache-repair 类，")
    print("     所以它们获得了跨类证据——复用靠**组合**，不靠把资产改得更笼统。")
    print("  2. flow.install 只在 dep-repair 类验证过。它不是坏资产，只是**未知**是否可复用。")
    print("     账本的作用是让这个区别可见，而不是惩罚窄资产。")
    print("  3. 探索段不挂 asset_id，所以它做对的事**不累积复用证据**。")
    print("     复用只能靠主动在新任务类上评估，被动观察不算数。")
    print()
    print("  绑定检查（把目标环境暴露的状态喂进来，看哪些资产绑不上）：")
    full_env = {"repo": "demo", "build": "broken", "cause": "missing_dep",
                "cause_known": True, "tests": "unknown"}
    print(f"    完整环境 {sorted(full_env)} → {binding_report(assets, full_env) or '全部可绑定'}")
    thin_env = {"repo": "demo", "build": "broken"}
    thin_missing = binding_report(assets, thin_env)
    print(f"    缺 cause 的环境 {sorted(thin_env)}：")
    for aid, handles in thin_missing.items():
        print(f"      {aid}: 缺 {handles}")
    print("    —— 这就是'状态句柄耦合'：只读 cause 的资产无法绑到不暴露 cause 的环境。")

    hr("8. 蒸馏：内部资产 → 泛用知识（导出，不是改写）")
    all_traces = [rec for path in sorted(RUN_DIR.glob("*.jsonl")) for rec in read_trace(path)]
    ledger = reuse_ledger(assets, results)
    cand = candidates(assets, ledger, all_traces)
    print("  候选（按价值排序：跨类已验证优先，其次是有反例的）：")
    for aid, why in cand:
        print(f"    {aid}: {why}")
    drafts = distill(assets, ledger, all_traces, commit=commit)
    existing = store.knowledge_derived_from()
    written, skipped = 0, 0
    for draft in drafts:
        if draft.derived_from in existing:
            skipped += 1
            continue
        store.save_knowledge(draft.knowledge)
        written += 1
    print()
    print(f"  蒸馏 {len(drafts)} 条：新写入 {written}，已存在跳过 {skipped}（按 derived_from 去重）")
    if drafts:
        k = drafts[0].knowledge
        print()
        print("  样例知识记录——注意 action=null，expects 从「后置条件」降级为「可校验预测」：")
        print(f"    id      : {k.id}")
        print(f"    claim   : {k.why.claim}")
        print(f"    entry   : {k.entry.to_dict()}")
        print(f"    expects : {k.expects}")
        print(f"    origin  : {k.origin}")
        print(f"    notes   : {k.notes}")
    print()
    print("  三条铁律：")
    print("  1. 导出而非改写——claim 由 entry/expects/origin 拼出，不引入新信息。")
    print("     自由总结那一步就是失真的入口：资产是验证过的，话不是。")
    print("  2. 带上反例——最值钱的出口不是'这条路有效'，而是'这几类必须区分'。")
    print("  3. 继承耐久性——源资产是 model_patch，知识也带短 TTL，否则怪癖永久存活。")

    hr("9. 知识层的失效检测：过期与竞争性预测")
    stored = store.load_knowledge()
    report = check_conflicts(stored, assets)
    print(f"  知识记录 {len(stored)} 条   过期: {len(report.stale)}   竞争性预测: {len(report.competing)}")
    for line in report.describe().splitlines():
        print("   ", line)
    print()
    print("  模拟一次资产改版（内存里把 flow.install 的版本 +1，不落盘）：")
    original_version = assets["flow.install"].version
    assets["flow.install"].version += 1
    for finding in stale_knowledge(stored, assets):
        print("   ", finding.describe())
    assets["flow.install"].version = original_version
    print()
    print("  两类发现的处置不同：")
    print("  - 过期（stale）：来源可精确判定 → 自动处理（标记 + 降权 + 重建），不占人的注意力")
    print("  - 竞争性预测（competing）：无法自动裁决 → 进人工确认队列")
    print("    原因是蒸馏丢掉了'这条主张发生在哪个决策点、在什么之后'的上下文，")
    print("    于是'两条互斥主张'与'两个先后步骤'在文本上不可区分。")
    print(f"  人工队列: {review_queue(report) or '空'}")

    hr("10. M2：跨运行账本 · 准入闸门 · 冷路径")

    # a) 跨运行账本（证据跨会话累积，按版本+模型分键）
    ledger = ReuseLedger().extend(results, assets)
    later = ReuseLedger().extend(measure.run_batch([TASK_A, TASK_B], seed0=200), assets)
    ledger.merge(later)
    print(f"  账本: {ledger.summary()}")
    print(f"  flow.rebuild 跨类证据: {ledger.transfer('flow.rebuild', assets)}")
    print(f"  flow.install 跨类证据: {ledger.transfer('flow.install', assets) or '无'}")
    print(f"  陈旧证据（版本已变，不参与当前判断）: {len(ledger.stale_cells(assets))}")

    # b) 准入闸门：配对 + 序贯检验，预算耗尽即拒绝
    slow = Asset.from_dict(assets["route.repair-missing-dep"].to_dict())
    slow.children = ["flow.inspect"] + slow.children
    rejected = gate(measure, slow, [TASK_A], max_pairs=20, repeats=6)
    print(f"  准入（给路线加一步冗余诊断）: {rejected.action} — {rejected.reason}")

    slow_assets = replace_asset(assets, slow)
    slow_runner = Runner(
        slow_assets,
        demo_toolbox(),
        agent=ExploreAgent(waste_prob=0.0),
        run_dir=RUN_DIR / "slow",
        model_version="fake-1",
        asset_set_commit=commit,
    )
    fast = Asset.from_dict(assets["route.repair-missing-dep"].to_dict())
    accepted = gate(slow_runner, fast, [TASK_A], max_pairs=40, repeats=12)
    print(f"  准入（候选去掉那一步）: {accepted.action} — {accepted.reason}")
    print("  —— 判定是字典序：质量不掉才看成本；预算用完仍无定论一律拒绝。")

    # c) 冷路径状态机
    lc = Lifecycle()
    lc.apply("flow.install", "keep")
    lc.apply("route.fix-generic", "cold", "误进，白走一步")
    lc.apply("flow.obsolete", "cold", "从未命中")
    lc.apply("flow.tests", "revert", "消融后质量上升")
    print(f"  状态分布: {lc.summary()}")
    print(f"  本轮回温配额: {lc.due(quota=1)}")
    lc.warmup("route.fix-generic", True)
    lc.warmup("flow.obsolete", False)
    lc.warmup("flow.obsolete", False)
    lc.warmup("flow.obsolete", False)
    print(f"  回温后状态分布: {lc.summary()}")
    print(f"  flow.obsolete → {lc.state('flow.obsolete').status} ({lc.state('flow.obsolete').reason})")
    print("  —— 冷路径不是单向门：池里还有冷资产时，配额至少 1。")

    hr("11. AgentSet：特化 Agent 与推理期")
    agentset = compile_agentset(
        assets,
        [
            {"agent_id": "agent.dep-repair", "route_id": "route.repair-missing-dep",
             "task_class": "dep-repair", "regression": ["task-a"]},
            {"agent_id": "agent.cache-repair", "route_id": "route.repair-cache",
             "task_class": "cache-repair", "regression": ["task-b"]},
        ],
        set_id="agentset.build-ops",
        factory_commit=commit,
    )
    print(f"  编译出 {len(agentset.agents)} 个专职 Agent，每个锁定资产快照：")
    for a in agentset.agents:
        print(f"    {a.id}: route={a.route} 锁定 {len(a.assets)} 资产 "
              f"boundary={a.boundary.entry.to_dict()}")

    serve = ServeRunner(agentset, demo_toolbox())
    print()
    print("  推理期（无 trace、无评估、无归因）：")
    for task in (TASK_A, TASK_B, TASK_C):
        res = serve.run(task)
        print(f"    {task['id']} → {res.status:8s} agent={res.agent_id or '-':20s} "
              f"步数={res.steps}  {res.reason}")
    print(f"  {serve.counters.describe()}")

    print()
    print("  成本对比（同一任务 task-a）：")
    n_records = sum(len(read_trace(p)) for p in RUN_DIR.glob("task-a-*.jsonl"))
    print(f"    训练模式：写 {n_records} 条 trace（候选集 / propensity / entry_basis / Q 明细）")
    print("    推理模式：写 0 条——ServeRunner 连 run_dir 参数都没有")
    print(f"    推理期只剩三个计数：{serve.counters.rates()}")

    print()
    print("  覆盖检查是实测的，不是静态比较（entry 是模型驱动的，没法比字符串）：")
    states = [TASK_A["state"], TASK_B["state"], TASK_C["state"]]
    base_stats = agentset.coverage_stats(states)
    print(f"    两个专职 Agent：多重认领率={base_stats['multi_claim_rate']:.2f} "
          f"无人认领率={base_stats['no_claim_rate']:.2f}")
    overlapping = compile_agentset(
        assets,
        [
            {"agent_id": "agent.dep-repair", "route_id": "route.repair-missing-dep",
             "task_class": "dep-repair"},
            {"agent_id": "agent.generic", "route_id": "route.fix-generic",
             "task_class": "build-repair"},
        ],
        set_id="agentset.overlap",
    )
    over_stats = overlapping.coverage_stats(states)
    print(f"    再加一个过松的 Agent：多重认领率={over_stats['multi_claim_rate']:.2f} "
          f"无人认领率={over_stats['no_claim_rate']:.2f} ← 边界重叠，编译期就该拦")
    print()
    print("  依赖方向：serve.py 只 import manifest / model / verify / tools。")
    print("  推理期加载不到 trace / ablation / ledger——这是结构断言，有测试钉住。")

    hr("12. 任务契约与产出物：验收是证据包，不是断言")
    store_art = ArtifactStore(RUN_DIR / "artifacts")
    contract = TaskContract(
        id="task-a",
        intent="把 demo 仓库的构建修好，并确认测试通过",
        acceptance={"build": "ok", "tests": "pass"},
        required_artifacts=["diagnosis"],
        max_steps=10,
    )
    print(f"  契约: intent={contract.intent!r}")
    print(f"        acceptance={contract.acceptance} required={contract.required_artifacts}")

    serve2 = ServeRunner(agentset, demo_toolbox())
    res = serve2.run(TASK_A, contract=contract)
    print(f"  执行 → {res.status}（{res.steps} 步）")

    ref = store_art.put(
        task_id="task-a", name="diagnosis",
        content="构建失败原因：依赖缺失。装依赖后重建，测试通过。",
        asset_set_commit=commit, env_fingerprint="fake-1", terminal_state=res.status,
        task_class="dep-repair",
    )
    print(f"  产出物落盘: {ref.id}  tier={ref.tier}  digest={ref.digest[:8]}…")
    print(f"  带环境指纹: commit={ref.asset_set_commit} env={ref.env_fingerprint}")

    ok, problems = verify_acceptance(contract, store_art, {"build": "ok", "tests": "pass"})
    print(f"  验收（断言 + 证据）: {'通过' if ok else problems}")

    print()
    print("  需求超出路线能力时，如实记放弃、不伪装成完成：")
    wide = TaskContract(id="task-a", intent="顺手把文档也更新了",
                        acceptance={"docs": "updated"}, max_steps=10)
    res2 = serve2.run(TASK_A, contract=wide)
    store_art.put(
        task_id="task-a", name="abandon-note",
        content="文档未更新：这条路线不覆盖文档改动",
        asset_set_commit=commit, env_fingerprint="fake-1", terminal_state=res2.status,
        task_class="dep-repair",
    )
    print(f"    {wide.intent!r} → {res2.status}")
    print(f"    {serve2.counters.describe()}")

    print()
    print("  归档策略：默认本地 · 被引用即升级 · 失败/放弃强制归档")
    store_art.touch(ref.id, promote_after=1)
    forced = store_art.enforce_policy()
    print("    diagnosis 被引用一次 → 升级归档")
    print(f"    强制归档: {forced}")
    print(f"    统计: {store_art.stats()}")
    print()
    print("  —— 只归档'高价值'会系统性丢掉失败证据，而失败是反例的唯一来源。")
    print()
    print("  回流：归档不是坟场，它是'这个类卡在哪'的查询入口")
    reopen = reopen_candidates(store_art)
    print(reopen_queue_text(reopen))
    print("  —— 建议按'能力缺口 > 契约缺口 > 边界缺口'排序，人决定要不要重开。")

    hr("13. 委派：把面积从 n² 压回 n")
    big_log = "构建日志行 " * 400  # 一个"很大但只用一次"的上下文
    task_big = {
        "id": "task-big",
        "task_class": "dep-repair",
        "state": {"repo": "demo", "build": "broken", "cause": "missing_dep",
                  "big_log": True, "log_blob": big_log},
    }
    print(f"  任务携带大日志: {len(big_log)} 字符 ≈ "
          f"{value_tokens({'log_blob': big_log})} token")
    print()

    direct = measure.run(task_big, seed=0, disabled=frozenset({"route.heavy-repair"}))
    delegated = measure.run(task_big, seed=0)
    print("  直做（在父上下文里逐步做）:")
    print(f"    route={direct.route}  步数={direct.steps}  面积={direct.area}")
    print("  委派（子代理只看 reads 切片）:")
    print(f"    route={delegated.route}  步数={delegated.steps}  面积={delegated.area}")
    ratio = delegated.area / max(direct.area, 1)
    print(f"    → 面积比 {ratio:.2f}×，省下 {(1 - ratio) * 100:.0f}%")
    print()
    print("  为什么能省：直做时每一步都带着那坨日志（面积随步数累积）；")
    print("  委派时父层只付一次，子代理在 {repo, build, cause} 的切片上工作。")
    print("  切片规格就是资产自己的 reads——不需要新的 schema。")
    print()
    print("  代价：子代理看不到父层上下文，切片必须写准。漏一个句柄，")
    print("  子任务会在信息不全的情况下'成功'——这比失败更危险。")

    hr("14. 特化就绪度：什么条件下才能冻结")
    dep_tasks = [
        {"id": f"task-a-{i}", "task_class": "dep-repair",
         "state": {"repo": "demo", "build": "broken", "cause": "missing_dep"}}
        for i in range(3)
    ]
    cache_tasks = [
        {"id": f"task-b-{i}", "task_class": "cache-repair",
         "state": {"repo": "demo", "build": "broken", "cause": "stale_cache"}}
        for i in range(3)
    ]
    readiness_runs = measure.run_batch(dep_tasks + cache_tasks, seed0=300)
    reports = plan(
        assets, readiness_runs,
        ["route.repair-missing-dep", "route.repair-cache", "route.fix-generic",
         "route.heavy-repair", "route.legacy"],
    )
    print(report_text(reports))
    print()
    print("  门槛是硬判定，不是打分：")
    print(f"    探索占比 ≤ {0.15:.0%}（最重要——路线之外还在兜底就不能冻）")
    print(f"    偏离率 ≤ {0.05:.0%}   实例数 ≥ 3（同一任务跑十次只算一个实例）")
    print()
    ready_set = compile_ready(assets, reports, "agentset.from-ready", factory_commit=commit)
    print(f"  编译出 {len(ready_set.agents)} 个专职 Agent（只收 READY 的）：")
    for agent in ready_set.agents:
        print(f"    {agent.id}: route={agent.route} 回归集={agent.regression}")
    if ready_set.agents:
        served = ServeRunner(ready_set, demo_toolbox())
        for task in dep_tasks[:1] + cache_tasks[:1]:
            res = served.run(task)
            print(f"    推理期 {task['id']} → {res.status}（{res.steps} 步）")
    print()
    print("  宁可晚特化，不可早特化：前者只是继续付训练期成本，")
    print("  后者会把未收敛的流程冻结成'看起来确定'的东西——而且没有 trace 可查。")

    hr("15. 对抗校验：从反例反推边界")
    samples = [(task, measure.run(task, seed=0)) for task in (TASK_A, TASK_B, TASK_C)]
    exs = counterexamples(assets, "route.fix-generic", samples)
    print("  要回答的不是'它做对了吗'，而是'它会在哪儿错'：")
    print(adversary_summary(exs))
    print()
    if exs:
        patched = apply_suggestions(assets, exs)
        route = patched["route.fix-generic"]
        print(f"  打补丁（副本，不动原资产）: invalid_when = {route.invalid_when}")
        patched_runner = Runner(
            patched, demo_toolbox(), agent=ExploreAgent(waste_prob=0.0),
            run_dir=RUN_DIR / "patched", model_version="fake-1",
            asset_set_commit=commit,
        )
        before = measure.run(TASK_C, seed=0)
        after = patched_runner.run(TASK_C, seed=0)
        print(f"  同一个任务：改前 route={before.route} deviation={before.deviation}")
        print(f"              改后 route={after.route} deviation={after.deviation}")
        print("  → 边界补上之后，它不再误进，而是回落到探索（然后自己修好）")
        heldout = heldout_from(exs, {t["id"]: t for t in (TASK_A, TASK_B, TASK_C)})
        print(f"  这些反例同时变成准入 held-out：{[h['id'] for h in heldout]}")
        print()
        print("  立场：只产出建议，不自动写入。一条反例就改边界，是用单样本过拟合——")
        print("  边界变更要走工厂的评审与准入。")

    hr("16. 通用评价层：同一把尺，量别人的 skill")
    eval_tasks = [
        EvalTask(id="t1", inputs=TASK_A["state"],
                 checks=[Check("build_ok", "build", "ok"),
                         Check("tests_pass", "tests", "pass")]),
        EvalTask(id="t2", inputs=TASK_A["state"],
                 checks=[Check("build_ok", "build", "ok")]),
    ]
    print("  任务与断言独立于我们的资产 schema：")
    print(f"    {eval_tasks[0].id}: {[c.name for c in eval_tasks[0].checks]}")

    ours = run_eval_suite(
        ServeSubject("agent.ours", agentset, demo_toolbox()), eval_tasks, repeats=2)
    print(f"  我们的 Agent : {ours.describe()}")

    def foreign_skill(inputs, seed):
        """一个'别人家的 skill'：只知道 inputs，不知道我们的任何结构。"""
        return {"build": "ok"}

    theirs = run_eval_suite(
        CallableSubject("skill.theirs", foreign_skill), eval_tasks, repeats=2)
    print(f"  别人的 skill : {theirs.describe()}")
    print("  —— 同一个 run_suite、同一套断言，两个完全不同的实现可以直接比。")

    print()
    print("  权威化的关键一步：用金丝雀证明评价器自己有分辨力")
    canaries = standard_canaries({"build": "ok", "tests": "pass"}, {})
    good_audit = run_audit(canaries, eval_tasks, repeats=2)
    print(f"    {good_audit.describe()}")

    class ClaimTrusting:
        name = "outcome"

        def evaluate(self, task, obs):
            return Dimension("outcome", 1.0 if obs.claimed_ok else 0.0)

    bad_audit = run_audit(canaries, eval_tasks, repeats=2,
                          registry=PluginRegistry([ClaimTrusting()]))
    print(f"    换成'采信自称成功'的评价器 → {bad_audit.describe()}")
    print()
    print("  —— 这一条最重要：连'自称成功但什么都没做'都分不出的评价器，")
    print("     给外部 skill 打的分没有意义，无论那个分看起来多漂亮。")

    hr("17. trace 校验")
    all_records = []
    for path in sorted(RUN_DIR.glob("*.jsonl")):
        all_records.extend(read_trace(path))
    problems = []
    for rec in all_records:
        problems.extend(rec.validate())
    print(f"记录数: {len(all_records)}  校验问题: {len(problems)}")
    for p in problems[:5]:
        print("  -", p)
    gaps = sum(1 for r in all_records if r.gap)
    devs = sum(1 for r in all_records if r.deviation)
    expl = sum(1 for r in all_records if r.asset_source == "explore")
    print(f"gap={gaps}  deviation={devs}  explore 步={expl}")

    hr("小结")
    print("M0 已具备：流元模型 / git 事实源 / 完备 trace / 图投影 / 引用完整性门禁")
    print("M1 已具备：效应闭包 / 空消融噪声地板 / 配对消融 / 字典序裁决 / 后置条件")
    print("M1.5 已具备：why / expects 三元组 / 复用账本 / 句柄绑定检查")
    print("下一步 (M2+)：跨任务聚合、held-out 置换准入、冷路径与回温、权重网络")


if __name__ == "__main__":
    main()
