"""规模验证：把同一族任务铺开到几十个数据形态上，看闭环会不会出问题。

**先说清这个实验能证明什么、不能证明什么：**

能证明 ——
- 闭环在不同数据规模/脏度/重复度下是否都收敛；
- 收敛轮数、最终面积的分布，有没有长尾；
- 死区/请人这些路径会不会在别的数据上被触发；
- 有没有崩溃、验收不一致。

不能证明 ——
- **泛化**：所有任务都是同一族（report）、同一份验收（冻结基准），
  换族之后还成不成立，这里测不出来。
- **复用红利**：要证明"训练出来的流能被别的族蹭到"，得做跨族迁移实验。

所以这是「鲁棒性验证」，不是「能力验证」。名字要叫准，否则跑一万次也只是
同一个结论重复一万次。
"""

import random
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from checks.golden import compare_with  # noqa: E402
from eel.isolation import create as create_sandbox  # noqa: E402
from eel.brief import Option, build as build_brief  # noqa: E402
from eel.control import LoopController  # noqa: E402
from eel.feedback import RuleFeedback  # noqa: E402
from eel.intake import ACCEPT, HUMAN, Proposal, adjudicate, validate_proposal  # noqa: E402
from eel.mutate import MERGE, apply, propose as propose_mutations  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from eel.trace import read_trace  # noqa: E402
from skills.xlsx_tools import skill_toolbox  # noqa: E402

WORK = ROOT / "runs" / "scale"
TRACES = ROOT / "runs" / "scale-trace"
N_TASKS = int(sys.argv[1]) if len(sys.argv) > 1 else 40


# ---------------------------------------------------------------- 任务生成
def reference_report(rows: list[list[str]]) -> dict:
    """任务原始定义的一次性参考实现（与 benchmark 用同一套规则）。"""
    cleaned, seen = [], set()
    for region, product, qty, price in rows:
        try:
            q, p = int(qty), float(price)
        except ValueError:
            continue
        if (region, product) in seen:
            continue
        seen.add((region, product))
        cleaned.append({"region": region, "product": product, "qty": q,
                        "price": p, "amount": q * p})
    agg: dict[str, list] = {}
    for r in cleaned:
        b = agg.setdefault(r["region"], [0, 0.0])
        b[0] += r["qty"]
        b[1] += r["amount"]
    return {
        "明细": [["region", "product", "qty", "price", "amount"]]
                + [[r["region"], r["product"], r["qty"], r["price"], r["amount"]]
                   for r in cleaned],
        "汇总": [["region", "qty", "amount"]]
                + [[k, v[0], v[1]] for k, v in sorted(agg.items())],
    }


def make_task(idx: int, rng: random.Random) -> tuple[dict, dict]:
    """按旋钮造一个任务：规模、脏行比例、重复键、列数。"""
    regions = ["east", "west", "north", "south"]
    products = ["a", "b", "c", "d", "e"]
    n_rows = rng.choice([5, 20, 60, 120, 240])
    dirty = rng.choice([0.0, 0.1, 0.25])
    dup = rng.choice([0.0, 0.15])

    rows: list[list[str]] = []
    for i in range(n_rows):
        region = rng.choice(regions)
        product = f"{rng.choice(products)}{rng.randint(0, 2)}"
        qty = str(rng.randint(1, 9))
        price = f"{rng.randint(1, 50)}"
        if rng.random() < dirty:
            qty = rng.choice(["", "x", "-1"])
        rows.append([region, product, qty, price])
        if rng.random() < dup:
            rows.append(list(rows[-1]))          # 重复键，测去重

    # 任务隔离：每个任务一个独立沙箱目录
    sandbox = create_sandbox(WORK, f"t{idx:03d}")
    task_dir = sandbox.workdir
    (task_dir / "sales.csv").write_text(
        "region,product,qty,price\n" + "\n".join(",".join(r) for r in rows) + "\n",
        encoding="utf-8")

    golden = {"sheets": reference_report(rows)}
    task = {"id": f"t{idx:03d}", "task_class": "xlsx-report",
            "done": "report exists",
            "state": sandbox.guard({"phase": "xlsx-report",
                                    "workdir": str(task_dir)})}
    return task, golden


# ---------------------------------------------------------------- 闭环
def run_fn(assets, task, seed):
    return Runner(assets, skill_toolbox(), run_dir=TRACES).run(task, max_steps=8)


def make_verify(golden):
    def verify(task):
        return compare_with(golden, Path(task["state"]["workdir"]))
    return verify


def per_asset_area(trace_path):
    out = {}
    try:
        for rec in read_trace(trace_path):
            aid = getattr(rec, "asset_id", None)
            if aid:
                out[aid] = out.get(aid, 0.0) + float(getattr(rec, "context_tokens", 0) or 0)
    except Exception:
        return out
    return out


def converge_one(task, golden, assets) -> dict:
    """对一个任务跑闭环，返回统计。"""
    ctrl = LoopController()
    agent = RuleFeedback()
    verify = make_verify(golden)
    route_id = assets.roots[0]
    rounds = 0
    escalated = False
    rejects: list[dict] = []

    for r in range(8):
        res = run_fn(assets, task, 0)
        ok, why = verify(task)
        quality = 1.0 if ok else 0.0
        control = ctrl.observe(quality, res.area, r)
        rounds = r
        if control.escalate:
            escalated = True
            break
        if not ok:
            return {"id": task["id"], "ok": False, "why": why[:60],
                    "rounds": r, "area": res.area, "escalated": escalated}
        opts = []
        per = per_asset_area(res.trace_path)
        total = sum(per.values()) or 1.0
        route = assets[route_id]
        for i, cand in enumerate(propose_mutations(assets, [], include_exploratory=True)):
            if cand.kind != MERGE:
                continue
            merged = [c for c in route.children
                      if c not in (cand.asset.children if cand.asset else [])]
            saved = sum(per.get(c, 0.0) for c in merged)
            if control.lr == 0 or saved < control.deadband_area:
                continue
            opts.append(Option(f"compress-{i}", cand.rationale,
                               assets=merged, steps_before=len(route.children),
                               steps_after=len(cand.asset.children),
                               delta_area=-saved, delta_quality=0.0,
                               provenance=f"占当前面积 {saved / total:.0%}"))
        if not opts:
            break
        brief = build_brief("xlsx-report", quality, area=res.area,
                            steps=len(route.children),
                            route=[c.split(".")[-1] for c in route.children],
                            rejects=rejects, options=opts,
                            budget={"lr": round(control.lr, 2)})
        choice = agent.propose(brief).choice
        if choice is None:
            break
        cand = None
        for i, c in enumerate(propose_mutations(assets, [], include_exploratory=True)):
            if c.kind == MERGE and f"compress-{i}" == choice:
                cand = c
                break
        if cand is None:
            break
        prop = Proposal(id=choice, author=HUMAN, kind="compress",
                        rationale=cand.rationale, assets=apply(assets, cand))
        if validate_proposal(assets, prop):
            rejects.append({"id": choice, "why": "结构不合法"})
            continue
        result = adjudicate(assets, prop, [task], run_fn, verify, None)
        if result.verdict == ACCEPT:
            assets = prop.assets
            rejects.clear()
        else:
            rejects.append({"id": choice, "why": "；".join(result.reasons)[:40]})

    final = run_fn(assets, task, 0)
    ok, why = verify(task)
    return {"id": task["id"], "ok": ok, "why": why[:60], "rounds": rounds,
            "area": final.area, "steps": final.steps, "escalated": escalated}


def main() -> None:
    rng = random.Random(20261201)
    specs = {s.id: s for s in load_specs(ROOT / "specs" / "skills")}
    base = compile_spec(specs["xlsx-report"])

    started = time.time()
    rows = []
    for i in range(N_TASKS):
        task, golden = make_task(i, rng)
        rows.append(converge_one(task, golden, base))

    ok = [r for r in rows if r["ok"]]
    print("=" * 78)
    print(f"规模验证：{N_TASKS} 个数据形态（同一族：report）")
    print("=" * 78)
    print(f"  收敛且验收通过：{len(ok)}/{len(rows)}")
    print(f"  升级（请人）：    {sum(1 for r in rows if r['escalated'])}")
    fails = [r for r in rows if not r["ok"]]
    if fails:
        print(f"  失败：{len(fails)}")
        for r in fails[:5]:
            print(f"    {r['id']}  {r['why']}")
    if ok:
        areas = sorted(r["area"] for r in ok)
        rounds = Counter(r["rounds"] for r in ok)
        steps = Counter(r["steps"] for r in ok)
        print(f"\n  面积  min {areas[0]:.0f} / 中位 {areas[len(areas)//2]:.0f} / "
              f"max {areas[-1]:.0f}")
        print(f"  轮数分布 {dict(sorted(rounds.items()))}")
        print(f"  步数分布 {dict(sorted(steps.items()))}")
    print(f"\n  用时 {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
