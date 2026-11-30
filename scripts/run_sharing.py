"""真跑一次，量跨类复用：两个技能类跑出来的 trace，看资产与工具有没有共享。

预期与实际可能不一致——这个脚本的意义就是**把预期撞到数据上**。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.share import collect  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from eel.trace import read_trace  # noqa: E402
from skills.xlsx_tools import make_simple, skill_toolbox  # noqa: E402

WORK = ROOT / "runs" / "share"
RUNS = ROOT / "runs" / "share-trace"
DATASETS = ("clean", "messy")


def main() -> None:
    specs = [s for s in load_specs(ROOT / "specs" / "skills")
             if s.id in ("xlsx-report", "xlsx-chart")]
    box = skill_toolbox()
    batches = []
    union = AssetSet(assets={}, roots=[])

    print("=" * 74)
    print("跑两个技能类，各自收 trace")
    print("=" * 74)
    for spec in specs:
        # 编译进**同一个 base**：内容相同的流会合并成一条（跨类复用）
        assets = compile_spec(spec, base=union)
        union = assets
        for dataset in DATASETS:
            root = make_simple(WORK / spec.id / dataset, dataset)
            task = {"id": f"{spec.id}-{dataset}", "task_class": spec.task_class,
                    "done": spec.done,
                    "state": {"phase": spec.task_class, "workdir": str(root)}}
            res = Runner(assets, box, run_dir=RUNS).run(task, max_steps=8)
            records = read_trace(res.trace_path)
            batches.append((spec.task_class, records))
            print(f"  {spec.id:12s} [{spec.task_class:12s}] {dataset:6s} "
                  f"success={res.success} steps={res.steps} area={res.area}")

    usage = collect(batches, union)

    print()
    print("=" * 74)
    print("复用计量")
    print("=" * 74)
    print("  " + usage.describe().replace("\n", "\n  "))

    print()
    print("  逐条资产被哪些类用过：")
    for aid in sorted(usage.asset_classes):
        classes = sorted(usage.asset_classes[aid])
        mark = "共享" if len(classes) > 1 else "独占"
        print(f"    [{mark}] {aid:44s} {classes}")

    print()
    if usage.flow_reuse_ratio() == 0.0:
        print("  结论：**流级复用为 0**。两个技能的流各自命名、互不共享——")
        print("        编译期按 spec 隔离，所以「资产跨类复用」这条主张目前没有实现。")
        print("        共享的只有工具（底座），流是按类复制的。")
    else:
        print(f"  流级复用率 {usage.flow_reuse_ratio():.0%}。")


if __name__ == "__main__":
    main()
