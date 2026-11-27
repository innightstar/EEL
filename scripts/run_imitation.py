"""技能模仿训练：以真实 skill 的声明为教师，看拆成流之后多了什么。

对照组：
- `monolith`：技能被整体调用一次（一条流干完五件事）
- `imitated`：把教师的五步声明拆成五条流，每步带 P/Q

评价器**独立重算**验收（不读学生自述）：重新用规约里的清洗规则算一遍，
再打开 xlsx 比对数值。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.ablation import summarize  # noqa: E402
from eel.mutate import MERGE, apply, evaluate, propose  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.skillim import (  # noqa: E402
    DATASETS,
    TEACHER,
    aggregate,
    imitated_assets,
    make_csv,
    monolith_assets,
    monolith_toolbox,
    skill_toolbox,
    _clean_rows,
)

WORK = ROOT / "runs" / "skill"
RUNS = ROOT / "runs" / "skill-trace"
MAX_STEPS = 8


def independent_check(workdir: Path) -> tuple[bool, str]:
    """评价器自己算一遍，再打开文件比对。不采信任何自述。"""
    import csv

    from openpyxl import load_workbook

    src = workdir / "sales.csv"
    out = workdir / "report.xlsx"
    if not out.exists():
        return False, "report.xlsx 不存在"
    with src.open(encoding="utf-8", newline="") as fh:
        expected_rows = _clean_rows(list(csv.DictReader(fh)))
    expected_summary = aggregate(expected_rows)

    wb = load_workbook(out, read_only=True)
    if {"明细", "汇总"} - set(wb.sheetnames):
        return False, f"缺 sheet：{wb.sheetnames}"

    detail = list(wb["明细"].iter_rows(min_row=2, values_only=True))
    if len(detail) != len(expected_rows):
        return False, f"明细行数 {len(detail)} != 期望 {len(expected_rows)}"

    got = {row[0]: (row[1], round(float(row[2]), 6))
           for row in wb["汇总"].iter_rows(min_row=2, values_only=True)}
    wb.close()  # 不关会锁住文件，导致下一次重铺目录失败
    if set(got) != set(expected_summary):
        return False, f"汇总区域 {sorted(got)} != {sorted(expected_summary)}"
    for region, (qty, amount) in got.items():
        exp = expected_summary[region]
        if qty != exp["qty"] or abs(amount - exp["amount"]) > 1e-6:
            return False, f"{region} 汇总 {qty}/{amount} != {exp['qty']}/{exp['amount']}"
    return True, f"明细 {len(detail)} 行，汇总 {len(got)} 区域，数值一致"


def task_for(tid: str, root: Path) -> dict:
    """构造任务。`done` 必须带上：核心默认判据是玩具域的 tests == pass。"""
    make_csv(root, Path(tid).name.split("-")[-1])
    return {"id": tid, "task_class": "xlsx-report",
            "done": "verified is_true",
            "state": {"phase": "report", "workdir": str(root)}}


def run_one(assets, toolbox, task, agent=None):
    """跑一次；每次跑前重铺 CSV（真域必须重置环境）。"""
    root = Path(task["state"]["workdir"])
    make_csv(root, Path(task["id"]).name.split("-")[-1])
    runner = Runner(assets, toolbox, agent=agent, run_dir=RUNS)
    return runner.run(task, max_steps=MAX_STEPS)


def main() -> None:
    variants = [
        ("task-clean", "clean", WORK / "clean"),
        ("task-dirty", "dirty", WORK / "dirty"),
        ("task-dup", "dup", WORK / "dup"),
    ]
    mono_assets, mono_box = monolith_assets(), monolith_toolbox()
    imi_assets, imi_box = imitated_assets(), skill_toolbox()

    print("=" * 78)
    print(f"教师：{TEACHER}")
    print("=" * 78)

    print()
    print("=" * 78)
    print("对照：整体调用 vs 拆成五条流")
    print("=" * 78)
    print(f"  {'变体':<12} {'主体':<10} {'成功':>5} {'步数':>5} {'面积':>7}  独立验收")
    rows = []
    for tid, dataset, root in variants:
        results = {}
        for label, assets, box in (("monolith", mono_assets, mono_box),
                                   ("imitated", imi_assets, imi_box)):
            task = task_for(f"{tid}-{dataset}", root)
            res = run_one(assets, box, task)
            ok, why = independent_check(root)
            results[label] = (res, ok, why)
            print(f"  {tid:<12} {label:<10} {str(res.success):>5} {res.steps:>5} "
                  f"{res.area:>7}  {'通过' if ok else '失败'}（{why[:34]}）")
        rows.append(results)

    print()
    print("=" * 78)
    print("拆成流的额外价值：失败可定位")
    print("=" * 78)
    broken = imitated_assets()
    route = broken["route.skill-report"]
    route.children = [c for c in route.children if c != "flow.data-validate"]
    task = task_for("task-dirty-dirty", WORK / "dirty")
    res = Runner(broken, imi_box, run_dir=RUNS).run(task, max_steps=MAX_STEPS)
    ok, why = independent_check(WORK / "dirty")
    print(f"  imitated 摘掉 data-validate → success={res.success} 验收={'通过' if ok else '失败'}")
    print(f"    能指出坏在哪：缺的是「数据校验」这一步；独立验收说 {why}")
    print()
    print("  monolith 只有一步，**没有任何可以单独摘掉的子步骤**——")
    print("  同样的缺陷只能整体注入（改 make_report 内部），注入后也指不出是哪一步坏。")
    print("  这就是「拆成流」买到的东西：不是成功率，是可定位性与可消融性。")

    print()
    print("=" * 78)
    print("模仿训练：在拆出的流上迭代（每轮接受一个合并）")
    print("=" * 78)
    current = imitated_assets()
    for r in range(0, 4):
        task_c = task_for("task-clean-clean", WORK / "clean")
        res = Runner(current, imi_box, run_dir=RUNS).run(task_c, max_steps=MAX_STEPS)
        ok, _ = independent_check(WORK / "clean")
        children = current["route.skill-report"].children
        print(f"  round {r}  步数 {res.steps}  面积 {res.area:6.1f}  "
              f"验收 {'通过' if ok else '失败'}  {' → '.join(c.split('.')[-1] for c in children)}")
        if r == 3:
            break

        def run(a, t, seed):
            root = Path(t["state"]["workdir"])
            make_csv(root, "clean")
            return Runner(a, imi_box, run_dir=RUNS).run(t, seed=seed, max_steps=MAX_STEPS)

        task_dict = task_for("task-clean-clean", WORK / "clean")
        best = None
        for cand in propose(current, [], include_exploratory=True):
            if cand.kind != MERGE or cand.route_id != "route.skill-report":
                continue
            ev = evaluate(current, cand, [task_dict], run, repeats=1)
            if not ev.applicable or ev.attempt.postcondition_failed:
                continue
            if ev.attempt.gain_area <= 0:
                continue
            if best is None or ev.attempt.gain_area > best[1].attempt.gain_area:
                best = (cand, ev)
        if best is None:
            print("    → 收敛：没有可接受的合并候选")
            break
        cand, ev = best
        current = apply(current, cand)
        print(f"    接受合并：Δ面积 {ev.attempt.gain_area:+.1f}"
              f"  知识留档 {cand.evidence.get('knowledge')}")

    print()
    print("  结论：拆成流不提高成功率（两者都能做对），提高的是**可定位性**与"
          "**可压缩性**；")
    print("        而压缩空间来自步骤间那几次决策——这正是技能声明里没有的东西。")


if __name__ == "__main__":
    main()
