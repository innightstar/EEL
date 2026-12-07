"""量一下：在我们的资产图上，两跳够不够？

内部用"结构化索引 + 两跳 Graph RAG"。我们的图不用抽——流自带 reads/writes，
边就是"谁产出这个句柄"。所以真正的问题是**深度**：

- 如果从外部输入到产物大多 ≤2 跳，两跳够；
- 如果有链条要 8 跳，两跳会取回半条链，拼不出可执行的路线。

顺带量一下：只给"当前可用句柄"，两跳能覆盖多少比例的流。
"""

import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_big_evolution as big  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402

EXTERNAL = {"workdir", "task", "state", "config"}


def analyse(assets, name: str) -> None:
    route = assets[assets.roots[0]]
    children = list(route.children)
    # 句柄 → 产出的流（同一句柄可能被多条写，取第一条足够用于深度分析）
    producer: dict[str, str] = {}
    for cid in children:
        for handle in assets[cid].writes:
            producer.setdefault(handle, cid)

    # 每个流的依赖深度 = 它 read 的句柄里，最深的那个深度 + 1
    depth: dict[str, int] = {}
    changed = True
    guard = 0
    while changed and guard < 100:
        changed = False
        guard += 1
        for cid in children:
            best = 0
            reachable = True
            for handle in assets[cid].reads:
                if handle in EXTERNAL:
                    continue
                src = producer.get(handle)
                if src is None or src not in depth:
                    reachable = False
                    continue
                best = max(best, depth[src])
            if reachable and cid not in depth:
                depth[cid] = best + 1
                changed = True

    unreached = [c for c in children if c not in depth]
    values = sorted(depth.values())
    print(f"\n{name}  路线 {len(children)} 步")
    if not values:
        print("  全部依赖于未知句柄，无法计算深度")
        return
    print(f"  深度分布：{values}")
    print(f"  最深 {max(values)} 跳，中位 {values[len(values)//2]} 跳")
    for k in (1, 2, 3):
        cover = sum(1 for v in values if v <= k) / len(children)
        print(f"  ≤{k} 跳能覆盖 {cover:.0%} 的流")
    if unreached:
        print(f"  无法定深度（依赖外部缺失句柄）：{len(unreached)} 条")


    # 注意：这里**不**统计"两跳可达多少条流"。
    # 检索可以近似（取回相邻的几条），但**执行**需要完整依赖闭包。
    # 闭包的大小就是上面那个深度分布——最深的流要等到第 5 跳才可执行。
    print(f"  → 执行这条路线需要**完整闭包**（{max(values)} 层依赖），"
          f"固定跳数在这里会被截断")


def main() -> None:
    specs = {s.id: s for s in load_specs(ROOT / "specs" / "skills")}
    base = None
    for sid in ("xlsx-report", "xlsx-chart", "xlsx-summary"):
        if sid in specs:
            base = compile_spec(specs[sid], base=base)
    if base is not None:
        analyse(base, "合并后的 3 个技能族")

    analyse(compile_spec(big.SPEC), "大任务（pro 族）")


if __name__ == "__main__":
    main()
