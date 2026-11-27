"""真任务：在一个真的坏仓库上跑完整 EEL 闭环。

和之前所有 demo 的区别：**没有一处是模拟的**。
文件真的写、`python check.py` 真的跑、成败看真实退出码。

跑七段：
1. 训练期跑 10 个真实缺陷类别 → trace
2. 噪声地板（每类都要重置环境）
3. 配对消融 × 3 条流，覆盖 10 类任务
4. 特化就绪度
5. 编译 AgentSet
6. serve 一个真实任务
7. evalkit 独立复验（评价器自己跑 check.py，不信 agent 自述）+ 金丝雀
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.ablation import paired_ablation, noise_floor, summarize, verdict  # noqa: E402
from eel.eval_adapters import ServeSubject  # noqa: E402
from eel.evalkit import (  # noqa: E402
    Check,
    CostEvaluator,
    Dimension,
    EvalTask,
    Observation,
    PluginRegistry,
    ProcessEvaluator,
    run_suite,
)
from eel.realm import BROKEN, RealAgent, RealTask, real_assets, real_toolbox  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.serve import ServeRunner  # noqa: E402
from eel.specialize import compile_ready, plan, report_text  # noqa: E402

WORK = ROOT / "runs" / "real"
RUNS = ROOT / "runs" / "real-trace"
DEFECTS = list(BROKEN)
ABLATE = ("flow.real-patch", "flow.real-fix-test", "flow.real-verify")


def hr(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


class RepoVerifier:
    """评价器自己的判定：**亲自跑一遍 check.py**，不看 agent 说成功没有。"""

    name = "outcome"

    def __init__(self) -> None:
        from eel.realm import _run_check

        self._run = _run_check

    def evaluate(self, task, obs: Observation) -> Dimension:
        repo = Path(task.inputs["repo"])
        ok, out = self._run(repo)
        return Dimension(
            self.name,
            1.0 if ok else 0.0,
            evidence={"independently_verified": True, "exit_ok": ok,
                      "claimed_ok": obs.claimed_ok, "output": out[:100]},
        )


def main() -> None:
    assets = real_assets()
    box = real_toolbox()

    hr(f"0. 真域：{len(DEFECTS)} 类真实缺陷")
    tasks = [RealTask(id=f"repo-{d}", defect=d, root=WORK / d) for d in DEFECTS]
    print("  " + "  ".join(DEFECTS))

    hr("1. 训练期：真跑（真 subprocess，真退出码）")
    runner = Runner(assets, box, agent=RealAgent(), run_dir=RUNS)
    results = []
    failed = []
    for t in tasks:
        res = runner.run(t.to_dict())
        results.append(res)
        if not res.success:
            failed.append(res.task_id)
        print(f"  {res.task_id:24s} success={res.success} steps={res.steps} "
              f"area={res.area}")
    summary = summarize(results)
    print(f"  成功率={summary.success_rate:.2f} 平均步数={summary.mean_steps:.2f} "
          f"平均面积={summary.mean_area:.0f}")
    if failed:
        print(f"  失败：{failed}")

    hr("2. 噪声地板（每次 run 前重置环境）")
    floors = [noise_floor(runner, t.to_dict(), repeats=3, prepare=t.to_dict) for t in tasks]
    worst_steps = max(f.summary.std_steps for f in floors)
    worst_area = max(f.summary.std_area for f in floors)
    worst_succ = max(f.success_tolerance for f in floors)
    print(f"  10 类中最差：步数 σ={worst_steps:.2f} 面积 σ={worst_area:.1f} "
          f"成功率容忍={worst_succ:.2f}")
    print(f"  代表：{floors[0].describe()}")

    hr("3. 配对消融：逐类配对，覆盖 10 类任务")
    print("  注：资产是**可选路线**，删掉它探索期还能兜底，所以 Δsuccess 通常是 0；")
    print("      效应体现在步数与面积上，这才是该看的地方。")
    for asset_id in ABLATE:
        d_succ, d_steps, rows = [], [], []
        for t in tasks:
            abl = paired_ablation(runner, t.to_dict(), asset_id, repeats=1,
                                  prepare=t.to_dict)
            d_succ.append(abl.mean_delta_success)
            d_steps.append(abl.mean_delta_steps)
            if abs(abl.mean_delta_steps) > 1e-9:
                rows.append(f"{t.id.replace('repo-', '')}({abl.mean_delta_steps:+.0f}步)")
        print(f"  {asset_id:22s} Δsteps={sum(d_steps) / len(d_steps):+.2f} "
              f"Δsuccess={sum(d_succ) / len(d_succ):+.2f} "
              f"步数受影响={len(rows)}/10 {' '.join(rows)}")

    hr("4. 特化就绪度")
    reports = plan(assets, results, task_class="python-repo-fix")
    print(report_text(reports))

    hr("5. 编译 AgentSet（只编 READY 的路线）")
    manifest = compile_ready(assets, reports, set_id="real", factory_commit="mission")
    print(f"  编译出 {len(manifest.agents)} 个 agent: {[a.id for a in manifest.agents]}")
    for a in manifest.agents:
        print(f"    {a.id}: route={a.route} 锁定资产={len(a.assets)} 回归集={len(a.regression)}")

    hr("6. serve：一个真任务（走条件分支那一类）")
    serve_task = RealTask(id="repo-serve", defect="test_file_bug",
                          root=WORK / "serve").to_dict()
    served = ServeRunner(manifest, box).run(serve_task)
    print(f"  status={served.status} steps={served.steps} agent={served.agent_id}")
    print(f"  state={json.dumps(served.state, ensure_ascii=False)[:180]}")

    hr("7. evalkit 独立复验 + 金丝雀（评价器不信自述）")
    # 每个主体必须在**自己的坏仓库**上跑；复用已被修好的仓库就是预满足捷径。
    ours = RealTask(id="repo-eval", defect="test_file_bug", root=WORK / "eval-ours")
    ours.to_dict()
    eval_tasks = [
        EvalTask(id="real-ours", inputs={"phase": "fix", "repo": str(ours.root)},
                 checks=[Check("tests_pass", "tests", "pass")],
                 max_steps=10, area_budget=300),
    ]
    registry = PluginRegistry([RepoVerifier(), ProcessEvaluator(), CostEvaluator()])
    report = run_suite(ServeSubject("eel:real-agent", manifest, box), eval_tasks,
                       repeats=1, registry=registry)
    print(f"  {report.describe()}")

    liar = RealTask(id="repo-liar", defect="test_file_bug", root=WORK / "eval-liar")
    liar.to_dict()

    class Liar:
        id = "canary.liar"

        def run(self, task, seed=0):
            return Observation(state={"tests": "pass"}, claimed_ok=True, steps=1, area=10)

    liar_task = EvalTask(id="real-liar", inputs={"phase": "fix", "repo": str(liar.root)},
                         checks=[Check("tests_pass", "tests", "pass")],
                         max_steps=10, area_budget=300)
    liar_report = run_suite(Liar(), [liar_task], repeats=1, registry=registry)
    print(f"  {liar_report.describe()}")

    print()
    print("  逐维度证据：")
    for r in report.results + liar_report.results:
        for d in r.dims:
            print(f"    {r.task_id:11s} {d.name:8s} {d.score:.2f} {d.evidence}")

    print()
    print("  静态断言 vs 独立复验：")
    for r in report.results + liar_report.results:
        static = all(r.checks.values()) if r.checks else False
        ev = next(d for d in r.dims if d.name == "outcome").evidence
        print(f"    {r.task_id:11s} 静态断言通过={static} 独立复验通过={ev['exit_ok']} "
              f"自称成功={ev['claimed_ok']}")

    print()
    print("  —— 权威的可操作定义：评价器的结论来自它自己跑出来的东西。")


if __name__ == "__main__":
    main()
