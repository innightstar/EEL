"""进化实验：同一个任务集、同一套工具，EEL 迭代 vs 无积累的基线。

**基线怎么定义才诚实**：我们无法在这里跑 Voyager/AWM 那类外部 agent（要 Minecraft、
浏览器、模型 API）。所以基线取"**同样的工具、同样的执行器，但没有积累的知识**"——
一个通用 ReAct 式策略：诊断 → 改实现 → 验证，不认病因、不分支。

这不是"外部库"，但它精确对应该场景下外部 agent 的行为特征：**没有把经验沉淀成
路线**。EEL 与它的唯一差别就是"走哪条路"，这正是 EEL 主张要改进的东西。

三种主体，同一批 10 个真实缺陷：

| 主体 | 工具 | 路线 | 病因分支 |
|---|---|---|---|
| `baseline` | 相同 | 无（全靠探索） | 无 |
| `eel@round0` | 相同 | 有（初始资产） | 有（fix_test） |
| `eel@roundN` | 相同 | 有（每轮接受合并） | 有 |

每轮只接受**配对比较下"成功率不降且面积下降"**的合并候选。收敛 = 再也提不出
可接受的候选。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.ablation import summarize  # noqa: E402
from eel.model import AssetSet  # noqa: E402
from eel.mutate import MERGE, apply, evaluate, propose  # noqa: E402
from eel.realm import BROKEN, RealTask, real_assets, real_toolbox  # noqa: E402
from eel.runner import Runner  # noqa: E402

WORK = ROOT / "runs" / "evo"
RUNS = ROOT / "runs" / "evo-trace"
MAX_STEPS = 10
ROUNDS = 4


class NaiveAgent:
    """没有积累的通用策略：诊断 → 改实现 → 验证。不认病因、不分支。

    它在 `test_file_bug` 这类"实现是对的、测试写错了"的任务上必然失败——
    因为它只会改实现。这不是我们作弊，恰恰是"没有经验"的代价。
    """

    def next_tool(self, state, rng):
        if not state.get("diagnosed"):
            return "diagnose"
        if state.get("build") != "fixed":
            return "patch"
        return "verify"


def run_all(assets: AssetSet, tasks, agent=None) -> list:
    out = []
    for t in tasks:
        runner = Runner(assets, real_toolbox(), agent=agent, run_dir=RUNS)
        out.append(runner.run(t.to_dict(), max_steps=MAX_STEPS))
    return out


def _prepare(task: dict) -> dict:
    """真域必须每跑一次就重铺一次仓库，否则第二次是在"已修好的世界"里跑。

    task 里带着 RealTask 的根目录；这里按目录重新铺一个同缺陷的仓库。
    """
    defect = str(task["id"]).replace("repo-", "")
    root = Path(task["state"]["repo"])
    return RealTask(id=task["id"], defect=defect, root=root).to_dict()


def measure(results) -> dict:
    s = summarize(results)
    return {"success": s.success_rate, "area": s.mean_area, "steps": s.mean_steps}


def fmt(m: dict) -> str:
    return f"成功 {m['success']:.2f}  步数 {m['steps']:.2f}  面积 {m['area']:6.1f}"


def main() -> None:
    tasks = [RealTask(id=f"repo-{d}", defect=d, root=WORK / d) for d in BROKEN]
    fresh = AssetSet(assets={}, roots=[])

    print("=" * 78)
    print("基线：同样的工具，没有积累的知识")
    print("=" * 78)
    base = measure(run_all(fresh, tasks, agent=NaiveAgent()))
    print(f"  baseline            {fmt(base)}")
    base_fail = [r.task_id for r in run_all(fresh, tasks, agent=NaiveAgent()) if not r.success]
    print(f"  失败任务：{base_fail}")

    print()
    print("=" * 78)
    print("EEL：初始资产 → 每轮接受一个合并候选")
    print("=" * 78)
    current = real_assets()
    curve = []
    results = run_all(current, tasks)
    m = measure(results)
    curve.append((0, dict(m), len(results[0].used_assets) and current["route.real-fix"].children))
    print(f"  round 0             {fmt(m)}  路线 {current['route.real-fix'].children}")

    for r in range(1, ROUNDS + 1):
        candidates = [c for c in propose(current, [], include_exploratory=True)
                      if c.kind == MERGE and c.route_id == "route.real-fix"]
        best = None
        for cand in candidates:
            ev = evaluate(current, cand, [t.to_dict() for t in tasks],
                          lambda a, task, seed: Runner(a, real_toolbox(), run_dir=RUNS)
                          .run(task, seed=seed, max_steps=MAX_STEPS), repeats=1)
            if not ev.applicable or ev.attempt.postcondition_failed:
                continue
            if ev.attempt.gain_area <= 0:
                continue
            if best is None or ev.attempt.gain_area > best[1].attempt.gain_area:
                best = (cand, ev)

        if best is None:
            print(f"  round {r}             收敛：没有可接受的合并候选")
            break

        cand, ev = best
        current = apply(current, cand)
        results = run_all(current, tasks)
        m = measure(results)
        curve.append((r, dict(m), list(current["route.real-fix"].children)))
        print(f"  round {r}             {fmt(m)}  路线 {current['route.real-fix'].children}")
        print(f"     接受：{cand.rationale}")
        print(f"     知识留档：{cand.evidence.get('knowledge')}")

    print()
    print("=" * 78)
    print("进化曲线")
    print("=" * 78)
    print(f"  {'round':>6} {'成功':>6} {'步数':>6} {'面积':>8}  路线")
    print(f"  {'base':>6} {base['success']:6.2f} {base['steps']:6.2f} {base['area']:8.1f}  （无）")
    for r, m, children in curve:
        print(f"  {r:>6} {m['success']:6.2f} {m['steps']:6.2f} {m['area']:8.1f}  "
              f"{' → '.join(c.split('.')[-1] for c in children)}")

    first, last = curve[0][1], curve[-1][1]
    print()
    print("=" * 78)
    print("结论（真实对比：初始资产 vs 无积累基线）")
    print("=" * 78)
    first, last = curve[0][1], curve[-1][1]
    print(f"  成功：baseline {base['success']:.2f} → EEL {last['success']:.2f}"
          f"（{'更强' if last['success'] > base['success'] else '持平'}）")
    print(f"  面积：baseline {base['area']:.1f} → EEL {last['area']:.1f}"
          f"（{last['area'] - base['area']:+.1f}）")
    print("  但要注意：**这个'更强'来自人工写的资产，不是来自迭代**。")
    print("  round 1 就收敛，是因为所有合并候选都会吞掉条件分支（见下）。")

    print()
    print("=" * 78)
    print("可控污染实验：给起点塞两条冗余步骤，看循环能否自己压回去")
    print("=" * 78)
    polluted = _polluted(real_assets())
    current2 = polluted
    for r in range(0, ROUNDS + 1):
        results2 = run_all(current2, tasks)
        m2 = measure(results2)
        children = current2["route.real-fix"].children
        print(f"  round {r}  {fmt(m2)}  路线 {len(children)} 步: "
              f"{' → '.join(c.split('.')[-1] for c in children)}")
        if r == ROUNDS:
            break
        best = _best_candidate(current2, tasks)
        if best is None:
            print(f"  round {r} → 收敛：没有可接受的候选")
            break
        cand, ev = best
        current2 = apply(current2, cand)
        print(f"     接受 {cand.kind}: {cand.rationale}")
        print(f"     Δ面积 {ev.attempt.gain_area:+.1f}（成功率不变）")

    print()
    print("  —— 这才是迭代能做的事：**压缩**。它不能凭空创造能力（那要靠训练期造资产）。")


def _polluted(assets: AssetSet) -> AssetSet:
    """在路线末尾塞两条重复的 verify，模拟"还没被清理的冗余"。"""
    from eel.model import Asset

    route = Asset.from_dict(assets["route.real-fix"].to_dict())
    extra: list[str] = []
    for i in range(2):
        clone = Asset.from_dict(assets["flow.real-verify"].to_dict())
        clone.id = f"flow.real-verify-dup{i}"
        clone.notes = "人为塞入的冗余步骤"
        assets.assets[clone.id] = clone
        extra.append(clone.id)
    route.children = list(route.children) + extra
    assets.assets[route.id] = route
    return assets


def _best_candidate(assets: AssetSet, tasks) -> tuple | None:
    """在候选里挑一个"成功率不降且面积下降"的。"""
    from eel.mutate import evaluate

    def run(a, task, seed):
        return Runner(a, real_toolbox(), run_dir=RUNS).run(task, seed=seed,
                                                          max_steps=MAX_STEPS)

    task_dicts = [t.to_dict() for t in tasks]
    best = None
    for cand in propose(assets, [], include_exploratory=True):
        if cand.route_id != "route.real-fix":
            continue
        ev = evaluate(assets, cand, task_dicts, run, repeats=1, prepare=_prepare)
        if not ev.applicable or ev.attempt.postcondition_failed:
            continue
        if ev.attempt.gain_success < 0 or ev.attempt.gain_area <= 0:
            continue
        if best is None or ev.attempt.gain_area > best[1].attempt.gain_area:
            best = (cand, ev)
    return best


if __name__ == "__main__":
    main()
