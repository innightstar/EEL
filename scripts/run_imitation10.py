"""10 轮外部 skill 模仿训练：EEL 能否从"未知任务"探索出流并持续优化。

隔离关系（这是本次实验的前提）：

```
specs/skills/*.json   教师声明（数据）
        │  eel/spec.py 通用编译
        ▼
流 + 路线（eel/ 不知道 xlsx 存在）
        │  skills/xlsx_tools.py 技能实现
        ▼
真 xlsx 文件
        │  checks/xlsx_checks.py 独立验收（pandas，另一条代码路径）
        ▼
通过 / 失败
```

10 轮里，每轮对**当时最好的一组资产**跑一次优化：先试结构提案（drop/merge），
按配对比较接受，然后重测。曲线记录每轮的面积与验收。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checks.xlsx_checks import check_chart, check_report  # noqa: E402
from eel.mutate import MERGE, apply, evaluate, propose  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.spec import SkillSpec, compile_spec, load_specs  # noqa: E402
from skills.xlsx_tools import skill_toolbox  # noqa: E402

WORK = ROOT / "runs" / "im10"
RUNS = ROOT / "runs" / "im10-trace"
MAX_STEPS = 8
ROUNDS = 10

DATASETS = {
    "clean": [["east", "a", "2", "10"], ["east", "b", "1", "30"], ["west", "a", "5", "10"]],
    "dirty": [["east", "a", "2", "10"], ["east", "b", "", "30"],
              ["west", "a", "x", "10"], ["west", "b", "4", "5"]],
    "dup": [["east", "a", "2", "10"], ["east", "a", "9", "99"], ["west", "b", "1", "20"]],
}


def make_csv(root: Path, name: str) -> None:
    import csv
    import shutil

    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "sales.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["region", "product", "qty", "price"])
        w.writerows(DATASETS[name])


def task_for(spec: SkillSpec, dataset: str, root: Path) -> dict:
    make_csv(root, dataset)
    return {
        "id": f"{spec.id}-{dataset}",
        "task_class": spec.task_class,
        "done": spec.done,
        "state": {"phase": spec.task_class, "workdir": str(root)},
    }


def verify(spec: SkillSpec, root: Path) -> tuple[bool, str]:
    return check_chart(root) if spec.id == "xlsx-chart" else check_report(root)


def measure(specs, assets_by_spec, box) -> tuple[float, float, int, list[str]]:
    """在当前资产上跑全部任务，返回 (成功率, 平均面积, 总步数, 失败清单)。"""
    total_area = 0.0
    total_steps = 0
    ok_count = 0
    failures: list[str] = []
    n = 0
    for spec in specs:
        for dataset in ("clean", "dirty", "dup"):
            root = WORK / spec.id / dataset
            task = task_for(spec, dataset, root)
            res = Runner(assets_by_spec[spec.id], box, run_dir=RUNS).run(
                task, max_steps=MAX_STEPS)
            passed, why = verify(spec, root)
            total_area += res.area
            total_steps += res.steps
            n += 1
            if passed:
                ok_count += 1
            else:
                failures.append(f"{spec.id}/{dataset}: {why}")
    return ok_count / n, total_area / n, total_steps // n, failures


def main() -> None:
    specs = load_specs(ROOT / "specs" / "skills")
    box = skill_toolbox()
    assets = {s.id: compile_spec(s) for s in specs}

    print("=" * 84)
    print("隔离检查")
    print("=" * 84)
    for s in specs:
        print(f"  教师 {s.teacher}")
        print(f"    声明：{s.declared[:52]}…")
        print(f"    编译出 {len(assets[s.id].assets)} 个资产（{len(s.steps)} 流 + 1 路线）")
    print("  eel/ 内的域知识检查（框架不该知道具体技能）：")
    forbidden = ["import openpyxl", "from skills", "import skills",
                 "csv_load", "xlsx_write", "chart_write"]
    leaked = []
    for path in (ROOT / "eel").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            if needle in text:
                leaked.append(f"{path.name}: {needle}")
    print(f"    泄漏 {len(leaked)} 处" + ("" if not leaked else f"：{leaked}"))

    print()
    print("=" * 84)
    print(f"10 轮模仿训练（{len(specs)} 个教师 × 3 个数据变体）")
    print("=" * 84)
    print(f"  {'轮':>3} {'成功率':>7} {'均面积':>8} {'均步数':>7}  动作")
    curve = []
    for r in range(ROUNDS + 1):
        rate, area, steps, failures = measure(specs, assets, box)
        curve.append((r, rate, area, steps))
        action = ""
        if r == ROUNDS:
            print(f"  {r:>3} {rate:7.2f} {area:8.1f} {steps:7d}  （结束）")
            break

        # 每轮：在所有教师的所有路线上找一个"成功率不降且面积下降"的合并
        best = None
        for spec in specs:
            current = assets[spec.id]
            route_id = current.roots[0]
            task_dicts = [task_for(spec, d, WORK / spec.id / d)
                          for d in ("clean", "dirty", "dup")]

            def run(a, t, seed, _spec=spec):
                root = Path(t["state"]["workdir"])
                make_csv(root, t["id"].split("-")[-1])
                return Runner(a, box, run_dir=RUNS).run(t, seed=seed, max_steps=MAX_STEPS)

            for cand in propose(current, [], include_exploratory=True):
                if cand.kind != MERGE or cand.route_id != route_id:
                    continue
                ev = evaluate(current, cand, task_dicts, run, repeats=1)
                if not ev.applicable or ev.attempt.postcondition_failed:
                    continue
                if ev.attempt.gain_area <= 0:
                    continue
                if best is None or ev.attempt.gain_area > best[2].attempt.gain_area:
                    best = (spec, cand, ev)

        if best is None:
            print(f"  {r:>3} {rate:7.2f} {area:8.1f} {steps:7d}  收敛：无可用合并")
            continue

        spec, cand, ev = best
        assets[spec.id] = apply(assets[spec.id], cand)
        action = f"合并 {spec.id}：Δ面积 {ev.attempt.gain_area:+.0f}"
        print(f"  {r:>3} {rate:7.2f} {area:8.1f} {steps:7d}  {action}")

    print()
    print("=" * 84)
    print("进化曲线")
    print("=" * 84)
    first, last = curve[0], curve[-1]
    print(f"  成功率：{first[1]:.2f} → {last[1]:.2f}")
    print(f"  均面积：{first[2]:.1f} → {last[2]:.1f}（{last[2] - first[2]:+.1f}，"
          f"{(last[2] / first[2] - 1) * 100:+.0f}%）")
    print(f"  均步数：{first[3]} → {last[3]}")
    print()
    print("  每轮都拿独立验收（pandas 重算）判定，不采信学生自述。")
    print("  失败清单（最后一轮）：")
    _, _, _, failures = measure(specs, assets, box)
    for f in failures or ["（无）"]:
        print(f"    - {f}")


if __name__ == "__main__":
    main()
