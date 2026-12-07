"""把 PID 控制器接进闭环：学习率、死区筛选项、死区积分请人、每轮 git 存档。

三个部件各自解决一个具体问题：

| 部件 | 解决的问题 |
|---|---|
| 死区筛选项 | 模型会追 0.7% 的收益，来回试——震荡 |
| 学习率 | 早期要快，后期要稳；前 2–3 轮加速 |
| 死区积分请人 | 卡在死区时该人看一眼，而不是无限自动试 |
| 每轮 git 提交 | 敢放大学习率的前提：任何一步都能回退 |
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_big_evolution as big  # noqa: E402
from checks.xlsx_pro import score  # noqa: E402
from eel.brief import Option, build as build_brief  # noqa: E402
from eel.control import LoopController, checkpoint  # noqa: E402
from eel.isolation import create as create_sandbox  # noqa: E402
from eel.feedback import ModelFeedback, RuleFeedback  # noqa: E402
from eel.intake import ACCEPT, adjudicate, record, validate_proposal  # noqa: E402
from eel.mutate import MERGE, apply, propose as propose_mutations  # noqa: E402
from eel.spec import compile_spec  # noqa: E402
from eel.store import AssetStore  # noqa: E402
from eel.trace import read_trace  # noqa: E402

STATE = ROOT / "runs" / "state"
MEASURE_DIR = ROOT / "runs" / "measure"
ROUNDS = 10


def per_asset_area(trace_path) -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        records = read_trace(trace_path)
    except Exception:
        return out
    for rec in records:
        aid = getattr(rec, "asset_id", None)
        if aid:
            out[aid] = out.get(aid, 0.0) + float(getattr(rec, "context_tokens", 0) or 0)
    return out


def measure(assets, attempt: int = 0):
    """度量必须走沙箱：否则会和别的任务共用 `runs/big/<dataset>`，
    上一轮的输入目录会被覆盖，并行时更是直接互踩。"""
    quality = area = 0.0
    notes: list[str] = []
    per: dict[str, float] = {}
    for dataset in ("clean", "messy"):
        sandbox = create_sandbox(MEASURE_DIR, dataset, attempt=attempt)
        big.make_inputs(sandbox.workdir, dataset)
        task = {"id": f"measure-{dataset}", "task_class": big.SPEC.task_class,
                "done": big.SPEC.done,
                "state": sandbox.guard({"phase": big.SPEC.task_class,
                                        "workdir": str(sandbox.workdir)})}
        res = big.run(assets, task, 0)
        got, why = score(Path(task["state"]["workdir"]))
        quality += got
        area += res.area
        for k, v in per_asset_area(res.trace_path).items():
            per[k] = per.get(k, 0.0) + v / 2
        if got < 1.0:
            notes.append(f"{dataset}: {why}")
    return quality / 2, area / 2, notes, per


def options_for(assets, area_by_asset, control):
    opts: list[Option] = []
    route = assets[assets.roots[0]]
    steps = len(route.children)
    if not any("write-pro" in c for c in route.children):
        opts.append(Option(
            "plan-pro", "补齐缺失能力：join / 品类 / 四页输出",
            assets=["flow.big.join", "flow.big.agg-category", "flow.big.write-pro"],
            steps_before=steps, steps_after=steps + 3,
            delta_quality=+1.00,
            provenance="基准差异指出的缺口（缺 join 列 / 品类 / 区域）"))
    total = sum(area_by_asset.values()) or 1.0
    for i, cand in enumerate(propose_mutations(assets, [], include_exploratory=True)):
        if cand.kind != MERGE:
            continue
        after = len(cand.asset.children) if cand.asset is not None else steps
        merged_away = [c for c in route.children
                       if c not in (cand.asset.children if cand.asset else [])]
        saved = sum(area_by_asset.get(c, 0.0) for c in merged_away)
        # 死区：预期收益小于它就不必再试——这是抑制震荡的地方
        if control.lr == 0 or (control.lr > 0 and saved < control.deadband_area):
            continue
        opts.append(Option(
            f"compress-{i}", cand.rationale,
            assets=merged_away, steps_before=steps, steps_after=after,
            delta_area=-saved, delta_quality=0.0,
            provenance=f"合并 {len(merged_away)} 条流；占当前面积 {saved / total:.0%}"))
    return opts


def proposal_for(assets, option_id):
    if option_id == "plan-pro":
        return big.plan_proposal(assets)
    if option_id.startswith("compress-"):
        for i, cand in enumerate(propose_mutations(assets, [], include_exploratory=True)):
            if cand.kind == MERGE and f"compress-{i}" == option_id:
                from eel.intake import HUMAN, Proposal

                return Proposal(id=option_id, author=HUMAN, kind="compress",
                                rationale=cand.rationale, assets=apply(assets, cand))
    return None


def main() -> None:
    use_model = "--model" in sys.argv
    agent = ModelFeedback(_caller()) if use_model else RuleFeedback()
    controller = LoopController()
    STATE.mkdir(parents=True, exist_ok=True)   # git init 需要目录已存在
    store = AssetStore(STATE)
    store.init()

    current = compile_spec(big.SPEC)
    sha = checkpoint(store, current, "round 0: 初始资产")

    print("=" * 84)
    print("PID 闭环：学习率 / 死区 / 死区积分请人 / 每轮 git 存档")
    print("=" * 84)
    rejects: list[dict] = []
    for r in range(ROUNDS):
        quality, area, notes, per = measure(current)
        control = controller.observe(quality, area, r)
        print(f"\nround {r}  质量 {quality:.2f}  面积 {area:.1f}  "
              f"lr={control.lr:.2f}  改善 {control.gain:+.1%}  "
              f"积分 {control.integral:+.2f}  head {sha[:7]}")

        if control.escalate:
            print(f"  → 请人：{control.reason}")
            print(f"  → 可用 `git -C {STATE} log` 回看，或回退到任意 commit")
            break

        opts = options_for(current, per, control)
        if not opts:
            if control.lr == 0:
                print("  → 死区：剩余收益低于阈值，停止压缩"
                      f"（死区 ±{control.deadband_area:.0f}）")
            else:
                print("  → 没有可用候选")
            break

        brief = build_brief("big-report", quality, gaps=notes, area=area,
                            steps=len(current[current.roots[0]].children),
                            route=[c.split(".")[-1]
                                   for c in current[current.roots[0]].children],
                            rejects=rejects, options=opts,
                            budget={"lr": round(control.lr, 2),
                                    "deadband": round(control.deadband_area, 0)})
        decision = agent.propose(brief)
        print(f"  Agent：{decision.choice or '（不选）'}  ← {decision.why[:60]}")
        if decision.choice is None:
            print(f"  → Agent 不选（escalate={decision.escalate}）")
            break

        prop = proposal_for(current, decision.choice)
        if prop is None or validate_proposal(current, prop):
            print("  → 候选不合法，跳过")
            rejects.append({"id": decision.choice, "why": "结构不合法"})
            continue

        result = adjudicate(current, prop,
                            [big.task_for(d) for d in ("clean", "messy")],
                            big.run, big.verify, big.prepare)
        record(result, ROOT / "reports" / "pid-loop.jsonl")
        if result.verdict == ACCEPT:
            current = prop.assets
            rejects.clear()
            sha = checkpoint(store, current,
                             f"round {r}: {decision.choice} "
                             f"面积 {result.area[0]:.0f}→{result.area[1]:.0f}")
            print(f"  → accept  面积 {result.area[0]:.0f}→{result.area[1]:.0f}  "
                  f"commit {sha[:7]}")
        else:
            rejects.append({"id": decision.choice,
                            "why": "；".join(result.reasons)[:60]})
            print(f"  → {result.verdict}")

    q, a, _, _ = measure(current)
    print()
    print("=" * 84)
    print(f"最终：质量 {q:.2f}  均面积 {a:.1f}  步数 "
          f"{len(current[current.roots[0]].children)}  "
          f"提交 {len(store._git('log', '--oneline').splitlines())} 笔")
    if use_model:
        print(f"[模型] {agent._call.stats.describe()}")


def _caller():
    from integrations.deepseek import make_caller

    return make_caller()


if __name__ == "__main__":
    main()
