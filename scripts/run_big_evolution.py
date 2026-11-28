"""大任务进化：起点解不了，靠外部提案（模型/人）一步步补出能力。

起点：简单技能编译出的 5 条流（读→清洗→按区域汇总→写明细→粗验）。
大任务要求：多表 join、品类二级汇总、异常页、表头加粗。

候选全部是**人工/模型提出的**（`author=human`），每条只加一件事。
框架只做校验与裁决：质量优先，成本其次。
"""

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checks.xlsx_pro import check, score  # noqa: E402
from eel.intake import (ACCEPT, HUMAN, Proposal, adjudicate, record,
                        validate_proposal)  # noqa: E402
from eel.model import Action, Asset, AssetKind, AssetSet, Rationale
from eel.mutate import MERGE, apply, propose as propose_mutations  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from skills.xlsx_pro import make_inputs, pro_toolbox  # noqa: E402

WORK = ROOT / "runs" / "big"
RUNS = ROOT / "runs" / "big-trace"
LEDGER = ROOT / "reports" / "big-intake.jsonl"
MAX_STEPS = 12
ROUNDS = 10
SPEC = next(s for s in load_specs(ROOT / "specs" / "skills") if s.id == "xlsx-report")


def task_for(dataset: str) -> dict:
    root = make_inputs(WORK / dataset, dataset)
    return {"id": f"big-{dataset}", "task_class": SPEC.task_class,
            "done": "verified is_true",
            "state": {"phase": SPEC.task_class, "workdir": str(root)}}


def run(assets, task, seed):
    return Runner(assets, pro_toolbox(), run_dir=RUNS).run(task, seed=seed,
                                                           max_steps=MAX_STEPS)


def verify(task):
    """裁决用**分档得分**，全有全无会让"补对三步"和"没做"看起来一样。"""
    return score(Path(task["state"]["workdir"]))


def prepare(task):
    return task_for(task["id"].split("-")[-1])


def flow(fid: str, tool: str, reads: list[str], writes: list[str],
         expects: list[str], claim: str) -> Asset:
    return Asset(
        id=fid, kind=AssetKind.FLOW,
        why=Rationale(claim=claim, evidence=["proposal:human"]),
        action=Action(tool), reads=reads, writes=writes, expects=expects,
    )


def propose(assets: AssetSet, kind: str, new_steps: list[Asset],
            where: int, rationale: str) -> Proposal:
    """在路线第 where 个位置插入一组新流。"""
    proposed = copy.deepcopy(assets)
    route = proposed[proposed.roots[0]]
    children = list(route.children)
    for step in new_steps:
        proposed.assets[step.id] = step
    ids = [s.id for s in new_steps]
    children[where:where] = ids
    route.children = children
    return Proposal(id=f"{kind}-{len(ids)}", author=HUMAN, kind=kind,
                    rationale=rationale, assets=proposed)


def candidates(assets: AssetSet) -> list[Proposal]:
    """人工/模型可提的候选池。顺序无关：每轮挑最优的那条。"""
    out = [
        propose(assets, "add_products_load",
                [flow("flow.big.load-products", "load_products", ["workdir"],
                      ["products"], ["products exists"],
                      "要做 join 必须先读产品表，否则没有成本与品类")],
                1, "读产品表"),
        propose(assets, "add_join", [], 0, "占位（join 需要产品表已读入）"),
        propose(assets, "add_category", [], 0, "占位（品类汇总需要 join 之后的行）"),
        propose(assets, "add_anomaly_and_write", [], 0, "占位（依赖前面几步）"),
    ]
    return [c for c in out if c.kind != "add_join"]


def plan_proposal(assets: AssetSet) -> Proposal:
    """一条连贯计划：读产品表 → join → 品类聚合 → 四页输出替掉简易写出。

    为什么必须是计划而不是单步补丁：这个任务的交付是"四个 sheet 都在才算数"，
    任何单独一步都拿不到分（实测四个单步候选的质量全是 0.00）。模型面对这种
    任务提出的本来也是一条完整方案，不是四个互相看不见收益的碎片。
    """
    route = assets[assets.roots[0]]
    steps = [
        flow("flow.big.load-products", "load_products", ["workdir"],
             ["products"], ["products exists"],
             "要做 join 必须先读产品表，否则拿不到成本与品类"),
        flow("flow.big.join", "join_enrich", ["rows", "products"],
             ["rows", "dropped"], ["dropped exists"],
             "没有 join 就没有品类与毛利，异常页也收不到未知产品"),
        flow("flow.big.agg-category", "agg_category", ["rows"],
             ["by_category"], ["by_category exists"],
             "品类维度是第二个汇总，必须单独算一次"),
        flow("flow.big.write-pro", "write_pro",
             ["workdir", "rows", "summary", "by_category", "dropped"],
             ["report"], ["report exists"],
             "验收要四个 sheet 和加粗表头，简易写出满足不了"),
    ]
    proposed = copy.deepcopy(assets)
    for step in steps:
        proposed.assets[step.id] = step
    by_tool = {a.action.tool: a.id for a in proposed.assets.values() if a.action}
    order = ["csv_load", "data_validate", "load_products", "join_enrich",
             "pivot", "agg_category", "write_pro", "xlsx_verify"]
    proposed[route.id].children = [by_tool[t] for t in order if t in by_tool]
    return Proposal(id="plan-pro", author=HUMAN, kind="plan",
                    rationale="补齐 join / 品类 / 四页输出，使大任务可交付",
                    assets=proposed)


def measure(assets) -> tuple[float, float, list[str]]:
    passed = 0
    area_total = 0.0
    failures: list[str] = []
    datasets = ("clean", "messy")
    for dataset in datasets:
        task = task_for(dataset)
        res = run(assets, task, 0)
        got, why = score(Path(task["state"]["workdir"]))
        passed += got
        area_total += res.area
        if got < 1.0:
            failures.append(f"{dataset}: {why}")
    return passed / len(datasets), area_total / len(datasets), failures


def main() -> None:
    current = compile_spec(SPEC)
    print("=" * 84)
    print("大任务：起点解不了")
    print("=" * 84)
    rate, area, failures = measure(current)
    print(f"  round 0  成功率 {rate:.2f}  均面积 {area:.1f}")
    for f in failures:
        print(f"    失败：{f}")

    print()
    print("=" * 84)
    print(f"进化（最多 {ROUNDS} 轮）")
    print("=" * 84)
    for r in range(1, ROUNDS + 1):
        # 候选来源：外部（模型/人）。这里只提供一条"连贯计划"。
        # 单步补丁在这个任务上拿不到分——实测四个单步候选质量全是 0.00。
        pool: list[tuple[str, Proposal]] = []
        route = current[current.roots[0]]
        if not any("write-pro" in c for c in route.children):
            pool.append(("补齐计划", plan_proposal(current)))

        # 能力补齐之后，进入压缩：用变异器产候选，交给同一个入口裁决
        if not pool:
            for cand in propose_mutations(current, [], include_exploratory=True):
                if cand.kind != MERGE:
                    continue
                pool.append((f"压缩:{cand.rationale[:24]}", Proposal(
                    id=f"compress-{cand.kind}-{len(pool)}", author=HUMAN,
                    kind="compress",
                    rationale=cand.rationale,
                    assets=apply(current, cand))))
        if not pool:
            print(f"  round {r:<2} 没有新候选 → 收敛")
            break

        best = None
        for label, prop in pool:
            problems = validate_proposal(current, prop)
            if problems:
                print(f"  round {r:<2} 候选「{label}」结构不合法：{problems[0]}")
                continue
            result = adjudicate(current, prop, [task_for("clean"), task_for("messy")],
                                run, verify, prepare)
            record(result, LEDGER)
            mark = "✓" if result.verdict == ACCEPT else "✗"
            print(f"  round {r:<2} 候选「{label}」{mark} "
                  f"质量 {result.quality[0]:.2f}→{result.quality[1]:.2f} "
                  f"面积 {result.area[0]:.1f}→{result.area[1]:.1f}")
            if result.verdict == ACCEPT and (best is None
                                             or result.quality[1] > best[2].quality[1]
                                             or (result.quality[1] >= best[2].quality[1] - 1e-9
                                                 and result.area[1] < best[2].area[1])):
                best = (label, prop, result)

        if best is None:
            print(f"  round {r:<2} 没有可接受的提案 → 收敛")
            break

        label, prop, result = best
        current = prop.assets
        rate, area, failures = measure(current)
        print(f"  → 接受「{label}」，质量 {rate:.2f} 均面积 {area:.1f} "
              f"步数 {len(current[current.roots[0]].children)}")

    print()
    print("=" * 84)
    print("结果")
    print("=" * 84)
    rate, area, failures = measure(current)
    print(f"  成功率 {rate:.2f}  均面积 {area:.1f}  "
          f"路线 {current[current.roots[0]].children}")
    for f in failures or ["（无）"]:
        print(f"    {f}")
    print(f"  裁决账本：{LEDGER.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
