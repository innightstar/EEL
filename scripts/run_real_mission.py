"""真任务：在一个真的坏仓库上跑完整 EEL 闭环。

和之前所有 demo 的区别：**没有一处是模拟的**。
文件真的写、`python check.py` 真的跑、成败看真实退出码。

跑七段：
1. 训练期跑 3 个真实缺陷 → trace
2. 噪声地板
3. 配对消融（拿掉 verify）
4. 特化就绪度
5. 编译 AgentSet
6. serve 一个真实任务
7. 用 evalkit 独立复验（评价器自己跑 check.py，不信 agent 的自述）+ 金丝雀
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.ablation import noise_floor, paired_ablation, summarize, verdict  # noqa: E402
from eel.evalkit import (  # noqa: E402
    Check,
    Dimension,
    EvalTask,
    Observation,
    PluginRegistry,
    ProcessEvaluator,
    CostEvaluator,
    audit,
    run_suite,
)
from eel.eval_adapters import ServeSubject  # noqa: E402
from eel.realm import RealAgent, RealTask, real_assets, real_toolbox  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.serve import DONE, ServeRunner  # noqa: E402
from eel.specialize import compile_ready, plan, report_text  # noqa: E402

WORK = ROOT / "runs" / "real"
RUNS = ROOT / "runs" / "real-trace"
DEFECTS = ["wrong_result", "missing_file", "import_error"]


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

    hr("0. 真域：三个真实缺陷")
    tasks = []
    for i, defect in enumerate(DEFECTS):
        t = RealTask(id=f"repo-{defect}", defect=defect, root=WORK / f"case{i}")
        tasks.append(t)
        print(f"  {t.id:22s} 目录={t.root}")

    hr("1. 训练期：真跑（真 subprocess，真退出码）")
    runner = Runner(assets, box, agent=RealAgent(), run_dir=RUNS)
    results = []
    for t in tasks:
        task = t.to_dict()
        res = runner.run(task)
        results.append(res)
        print(f"  {res.task_id:22s} success={res.success} steps={res.steps} "
              f"route={res.route} area={res.area}")
    print(f"  成功率={summarize(results).success_rate:.2f}")

    hr("2. 噪声地板（真域必须重置环境，否则测的是「已修好之后再修」）")
    floor = noise_floor(runner, tasks[0].to_dict(), repeats=3, prepare=tasks[0].to_dict)
    print(f"  {floor.describe()}")

    hr("3. 配对消融：拿掉 verify / patch")
    for asset_id in ("flow.real-verify", "flow.real-patch"):
        abl = paired_ablation(runner, tasks[0].to_dict(), asset_id, repeats=3,
                              prepare=tasks[0].to_dict)
        v, why = verdict(abl, floor)
        print(f"  {asset_id:22s} Δsteps={abl.mean_delta_steps:+.2f} "
              f"Δsuccess={abl.mean_delta_success:+.2f} → {v}（{why}）")

    hr("4. 特化就绪度")
    reports = plan(assets, results, task_class="python-repo-fix")
    print(report_text(reports))

    hr("5. 编译 AgentSet（只编 READY 的路线）")
    manifest = compile_ready(assets, reports, set_id="real", factory_commit="mission")
    print(f"  编译出 {len(manifest.agents)} 个 agent: "
          f"{[a.id for a in manifest.agents]}")
    for a in manifest.agents:
        print(f"    {a.id}: route={a.route} 锁定资产={len(a.assets)} 回归集={len(a.regression)}")

    hr("6. serve：一个真任务，推理期不走探索")
    serve_task = RealTask(id="repo-serve", defect="wrong_result", root=WORK / "serve").to_dict()
    served = ServeRunner(manifest, box).run(serve_task)
    print(f"  status={served.status} steps={served.steps} agent={served.agent_id}")
    print(f"  state={json.dumps(served.state, ensure_ascii=False)[:160]}")

    hr("7. evalkit 独立复验 + 金丝雀（评价器不信自述）")
    # 关键：每个主体必须在**自己的坏仓库**上跑。
    # 上一节已经把 runs/real/serve 修好了；如果直接复用，评价器验到的是
    # "环境本来就好的"，任何主体都能拿满分——这就是预满足捷径。
    our_repo = RealTask(id="repo-eval", defect="wrong_result", root=WORK / "eval-ours")
    our_repo.to_dict()
    eval_tasks = [
        EvalTask(id="real-1", inputs={"phase": "fix", "repo": str(our_repo.root)},
                 checks=[Check("tests_pass", "tests", "pass")],
                 max_steps=10, area_budget=300),
    ]
    subject = ServeSubject("eel:real-agent", manifest, box)
    report = run_suite(subject, eval_tasks, repeats=1,
                       registry=PluginRegistry([RepoVerifier(), ProcessEvaluator(), CostEvaluator()]))
    print(f"  {report.describe()}")

    # 金丝雀：一个"说自己成功了"但根本没修的主体（自己的仓库，保持坏着）
    liar_repo = RealTask(id="repo-liar", defect="wrong_result", root=WORK / "eval-liar")
    liar_repo.to_dict()

    class Liar:
        id = "canary.liar"

        def run(self, task, seed=0):
            return Observation(state={"tests": "pass"}, claimed_ok=True, steps=1, area=10)

    liar_task = EvalTask(id="real-liar", inputs={"phase": "fix", "repo": str(liar_repo.root)},
                         checks=[Check("tests_pass", "tests", "pass")],
                         max_steps=10, area_budget=300)
    liar_report = run_suite(Liar(), [liar_task], repeats=1,
                            registry=PluginRegistry([RepoVerifier(), ProcessEvaluator(), CostEvaluator()]))
    print(f"  骗子主体: {liar_report.describe()}")
    print()
    print("  逐维度证据：")
    for r in report.results + liar_report.results:
        for d in r.dims:
            print(f"    {r.task_id:11s} {d.name:8s} {d.score:.2f} {d.evidence}")
    print()
    print("  静态断言（tests==pass）和独立复验（亲自跑 check.py）的区别：")
    for r in report.results + liar_report.results:
        static = all(r.checks.values()) if r.checks else False
        ev = next(d for d in r.dims if d.name == "outcome").evidence
        print(f"    {r.task_id:11s} 静态断言通过={static} 独立复验通过={ev['exit_ok']} "
              f"自称成功={ev['claimed_ok']}")

    print()
    print("  —— 这就是'权威'的可操作定义：评价器的结论来自它自己跑出来的东西，")


if __name__ == "__main__":
    main()
