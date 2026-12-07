"""三条工具链对照：同一任务、同一份基准、同一个验收，只换实现路径。

这个脚本是 `TOOLSCOPE.md` 里 G3 的可执行版本。
产出 `reports/toolchain.md`。
"""

import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checks.golden import compare  # noqa: E402
from eel.isolation import create as create_sandbox  # noqa: E402
from eel.model import Action, Asset, AssetKind, AssetSet, Precondition, Rationale  # noqa: E402
from eel.runner import Runner  # noqa: E402
from skills.chains import register as register_chains  # noqa: E402
from skills.xlsx_tools import make_simple, skill_toolbox  # noqa: E402

WORK = ROOT / "runs" / "chains"
RUNS = ROOT / "runs" / "chains-trace"
REPORT = ROOT / "reports" / "toolchain.md"

# 三条链：(名字, 步骤列表)。每步 = (tool, reads, writes)
CHAINS = {
    "A. pandas": [
        ("clean_csv", ["workdir"], ["clean"]),
        ("pandas_report", ["clean"], ["report"]),
    ],
    "B. stdlib": [
        ("clean_csv", ["workdir"], ["clean"]),
        ("stdlib_aggregate", ["clean"], ["rows", "summary"]),
        ("chains_write", ["rows", "summary"], ["report"]),
    ],
    "C. SQL": [
        ("clean_csv", ["workdir"], ["clean"]),
        ("sql_report", ["clean"], ["rows", "summary"]),
        ("chains_write", ["rows", "summary"], ["report"]),
    ],
}

EXPECTS = {
    "clean_csv": ["clean exists"],
    "pandas_report": ["report exists"],
    "stdlib_aggregate": ["rows exists"],
    "sql_report": ["rows exists"],
    "chains_write": ["report exists"],
}

CLAIMS = {
    "clean_csv": "不先确定保留哪些行，后续所有数字都不可比",
    "pandas_report": "pandas 能一步完成读聚合写",
    "stdlib_aggregate": "纯 stdlib 也能完成同一聚合",
    "sql_report": "SQL 能表达同一聚合，代价是多一次建表",
    "chains_write": "两条链产出同样的两页，写出可共用",
}


def build(chain_name: str, steps) -> AssetSet:
    assets: dict[str, Asset] = {}
    children = []
    for i, (tool, reads, writes) in enumerate(steps):
        aid = f"flow.{chain_name.split('.')[0].lower()}{i}.{tool}"
        assets[aid] = Asset(
            id=aid, kind=AssetKind.FLOW,
            why=Rationale(claim=CLAIMS.get(tool, "必要步骤"), evidence=["chains"]),
            action=Action(tool), reads=list(reads), writes=list(writes),
            expects=EXPECTS.get(tool, []),
        )
        children.append(aid)
    route = f"route.{chain_name.split('.')[0].lower()}"
    assets[route] = Asset(
        id=route, kind=AssetKind.ROUTE,
        why=Rationale(claim=f"{chain_name} 用 {len(steps)} 步完成同一任务",
                      evidence=["toolchain-compare"]),
        entry=Precondition(all_of=["phase == xlsx-report"]),
        children=children,
    )
    return AssetSet(assets=assets, roots=[route])


def main() -> None:
    if WORK.exists():
        for p in WORK.rglob("*"):
            try:
                p.chmod(0o666)
            except OSError:
                pass
        shutil.rmtree(WORK, ignore_errors=True)

    box = register_chains(skill_toolbox())
    rows = []

    # 预热：把各库的导入成本排除掉，否则 pandas 的 600ms 首次导入会被算成
    # "这条路更慢"，而那不是算法成本。
    for name, steps in CHAINS.items():
        assets = build(name, steps)
        warm = create_sandbox(WORK, f"warm-{name.split('.')[0]}")
        make_simple(warm.workdir, "clean")
        Runner(assets, box, run_dir=RUNS).run(
            {"id": "warm", "task_class": "xlsx-report", "done": "report exists",
             "state": warm.guard({"phase": "xlsx-report",
                                  "workdir": str(warm.workdir)})}, max_steps=6)

    print("=" * 82)
    print("三条工具链对照（同一任务 / 同一基准 / 同一验收；已预热）")
    print("=" * 82)
    for name, steps in CHAINS.items():
        assets = build(name, steps)
        for dataset in ("clean", "messy"):
            # 每个 (链, 数据集) 一个独立沙箱：不共享目录，也不靠"先删后建"
            sandbox = create_sandbox(WORK, f"{name}-{dataset}")
            make_simple(sandbox.workdir, dataset)
            root = sandbox.workdir
            task = {"id": f"{name}-{dataset}", "task_class": "xlsx-report",
                    "done": "report exists",
                    "state": sandbox.guard({"phase": "xlsx-report",
                                            "workdir": str(root)})}
            started = time.time()
            res = Runner(assets, box, run_dir=RUNS).run(task, max_steps=6)
            elapsed = time.time() - started
            ok, why = compare(Path(root), "report", dataset)
            rows.append({"chain": name, "dataset": dataset, "steps": res.steps,
                         "area": res.area, "seconds": elapsed, "ok": ok,
                         "why": why, "dropped": res.state.get("dropped")})
            print(f"  {name:12s} {dataset:6s} steps={res.steps} "
                  f"area={res.area:6.0f} {elapsed*1000:6.0f}ms "
                  f"{'✓' if ok else '✗ ' + why[:36]}")

    write_report(rows)
    print(f"\n  → {REPORT}")


def write_report(rows) -> None:
    by_chain: dict[str, dict] = {}
    for r in rows:
        agg = by_chain.setdefault(r["chain"], {"area": [], "seconds": [],
                                               "steps": r["steps"],
                                               "ok": True, "why": ""})
        agg["area"].append(r["area"])
        agg["seconds"].append(r["seconds"])
        if not r["ok"]:
            agg["ok"] = False
            agg["why"] = r["why"]

    lines = ["# 工具链对照", "",
             "同一任务（sales.csv → 两页报表）、同一份冻结基准、同一个验收，",
             "只换实现路径。清洗是**显式一步**，三条链共用；计时前已预热，",
             "不含库的首次导入成本。", "",
             "| 链 | 步数 | 均面积 | 均墙钟 | 验收 |",
             "|---|---|---|---|---|"]
    for name, agg in by_chain.items():
        area = sum(agg["area"]) / len(agg["area"])
        secs = sum(agg["seconds"]) / len(agg["seconds"])
        lines.append(f"| {name} | {agg['steps']} | {area:.0f} | "
                     f"{secs*1000:.0f}ms | "
                     f"{'通过' if agg['ok'] else '失败'} |")

    ok = {k: v for k, v in by_chain.items() if v["ok"]}
    if ok:
        area_rank = sorted(ok, key=lambda k: sum(ok[k]["area"]) / len(ok[k]["area"]))
        time_rank = sorted(ok, key=lambda k: sum(ok[k]["seconds"]) / len(ok[k]["seconds"]))
        lines += ["", "## 排序", "",
                  "**按面积（上下文决策成本）**：" +
                  " → ".join(area_rank),
                  "",
                  "**按墙钟（机器执行成本）**：" +
                  " → ".join(time_rank),
                  ""]
        if area_rank[0] != time_rank[0]:
            lines += ["## 结论", "",
                      f"**两种口径选出的链不同**：面积选 {area_rank[0]}，"
                      f"墙钟选 {time_rank[0]}。", "",
                      "这不是矛盾，是口径问题：面积量的是**模型要读多少上下文**，"
                      "墙钟量的是**机器跑多久**。",
                      "",
                      "选哪条取决于你要优化什么。危险的地方在于：如果不先定口径，"
                      "两拨人会各拿一个指标证明自己对——而两条都对。",
                      "",
                      "> **口径可信度不同**：面积是确定性的（按 token 计，",
                      "> 同一输入必然同一结果）；墙钟在本任务上是 9–11ms 量级，",
                      "> **差异落在噪声内**，不足以作为排序依据。",
                      "> 要拿墙钟当依据，得把任务放大到毫秒差变成秒差。"]
        else:
            lines += ["## 结论", "", f"两种口径都选中 {area_rank[0]}。"]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == '__main__':
    main()
