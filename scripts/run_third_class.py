"""验证复用红利：第三个类要付几条流的成本。

预测（上一轮写下的）：第三个类复用已有三步，只付自己那两步 → **2/5 = 40%**。

这个脚本真跑，把预测撞到数据上：
1. 单独编译第三个类 → 5 条流全要新建；
2. 编译进已有资产的 base → 只新建 2 条，三条共享；
3. 跑一遍确认它的路线真的能用共享资产工作（不是账面上的假复用）。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.runner import Runner  # noqa: E402
from eel.share import collect  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from eel.trace import read_trace  # noqa: E402
from skills.xlsx_extra import register as register_extra  # noqa: E402
from skills.xlsx_tools import make_simple, skill_toolbox  # noqa: E402

WORK = ROOT / "runs" / "third"
RUNS = ROOT / "runs" / "third-trace"


def toolbox():
    return register_extra(skill_toolbox())


def main() -> None:
    specs = {s.id: s for s in load_specs(ROOT / "specs" / "skills")}
    third = specs["xlsx-summary"]

    # ---- 已有资产：前两个技能编译到一起 ----
    base = None
    for spec_id in ("xlsx-report", "xlsx-chart"):
        base = compile_spec(specs[spec_id], base=base)

    # ---- A. 孤立编译：第三个类全要新建 ----
    alone = compile_spec(third)
    alone_flows = len(alone.assets) - 1

    # ---- B. 并入已有资产：只新建自己那几条 ----
    merged = compile_spec(third, base=base)
    merged_flows = len(merged.assets) - 2          # 减去两条路线
    route_flows = [c for c in merged[f"route.{third.id}"].children]
    shared = [f for f in route_flows if f in base.assets]
    new_ids = set(merged.assets) - set(base.assets) - {f"route.{third.id}"}

    print("=" * 74)
    print("第三个类需要新建几条流")
    print("=" * 74)
    print(f"  孤立编译：{alone_flows} 条全新建")
    print(f"  并入已有：新建 {len(new_ids)} 条 {sorted(new_ids)}")
    print(f"  复用     ：{len(shared)} 条（{sorted(shared)}）")
    ratio = len(new_ids) / alone_flows
    print(f"  → 训练宽度 {len(new_ids)}/{alone_flows} = {ratio:.0%}"
          f"（预测 40%）")

    # ---- C. 真跑一遍：共享资产能不能让它的路线工作 ----
    print()
    print("=" * 74)
    print("真跑：共享资产是否可用")
    print("=" * 74)
    batches = []
    union = merged
    from openpyxl import load_workbook

    for spec_id in ("xlsx-report", "xlsx-chart", "xlsx-summary"):
        spec = specs[spec_id]
        routes = [r for r in union.roots if r == f"route.{spec_id}"]
        for dataset in ("clean", "messy"):
            root = make_simple(WORK / spec_id / dataset, dataset)
            task = {"id": f"{spec_id}-{dataset}", "task_class": spec.task_class,
                    "done": spec.done,
                    "state": {"phase": spec.task_class, "workdir": str(root)}}
            res = Runner(union, toolbox(), run_dir=RUNS).run(task, max_steps=8)
            records = read_trace(res.trace_path)
            batches.append((spec.task_class, records))
            if spec_id != "xlsx-summary":
                continue
            wb = load_workbook(Path(root) / "report.xlsx", read_only=True)
            sheets = list(wb.sheetnames)
            board = wb["排行"].max_row - 1 if "排行" in sheets else -1
            wb.close()
            print(f"  {dataset:6s} success={res.success} steps={res.steps} "
                  f"area={res.area} sheets={sheets} 排行={board} 行")

    usage = collect(batches, union)
    print()
    print("  复用计量（含第三个类）：")
    print("  " + usage.describe().replace("\n", "\n  "))

    print()
    print("  注意：上面的「差额 ±2」不是红利，是均摊的算术。三个类都已经各自跑过，")
    print("        均摊只是把已付的成本重新分配，不会凭空产生节省。")
    print("        真正的红利是**训练宽度**：第三个类不必再取得那三条共享流。")
    print("        2/5 = 40%，这才是可省下的部分。")

    print()
    print("  第三个类实际用到的资产：")
    for aid in sorted(usage.asset_classes):
        classes = sorted(usage.asset_classes[aid])
        if third.task_class in classes:
            mark = "共享" if len(classes) > 1 else "独占"
            print(f"    [{mark}] {aid:38s} {classes}")


if __name__ == "__main__":
    main()
