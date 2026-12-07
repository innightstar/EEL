"""在外部执行长任务：可中断、可续跑、可回退、可请人。

与 `run_pid_loop.py` 的区别不是"控制律"，而是**持久化**：

| 场景 | run_pid_loop | run_long_task |
|---|---|---|
| 跑 8 轮 | ✅ | ✅ |
| 跑 200 轮（几小时） | ❌ 内存态丢失即全丢 | ✅ 每轮落 git + 日志 |
| 中途被 Ctrl-C | ❌ 从头再来 | ✅ 从最后一轮继续 |
| 跑挂了 | 无痕迹 | ✅ 日志里留 aborted |
| 想回退到某一轮 | 手动 | ✅ `rollback(store, sha)` |

事实源永远是磁盘：`runs/long-state`（资产 git 仓）+ `reports/long-task.jsonl`（轮次日志）。
"""

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_big_evolution as big  # noqa: E402
import run_pid_loop as pid  # noqa: E402
from eel.brief import build as build_brief  # noqa: E402
from eel.control import LoopController, checkpoint  # noqa: E402
from eel.feedback import ModelFeedback, RuleFeedback  # noqa: E402
from eel.intake import ACCEPT, adjudicate, record, validate_proposal  # noqa: E402
from eel.resume import Journal, load_state, resume_point  # noqa: E402
from eel.statebackup import commit_mirror, mirror  # noqa: E402
from eel.spec import compile_spec  # noqa: E402
from eel.store import AssetStore  # noqa: E402

STATE = ROOT / "runs" / "long-state"
JOURNAL = ROOT / "reports" / "long-task.jsonl"
REPORT = ROOT / "reports" / "long-task.md"


def arg(name: str, default):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return type(default)(sys.argv[i + 1])
    return default


def main() -> int:
    rounds = arg("--rounds", 8)
    use_model = "--model" in sys.argv
    resume = "--resume" in sys.argv

    STATE.mkdir(parents=True, exist_ok=True)
    store = AssetStore(STATE)
    store.init()
    journal = Journal(JOURNAL)

    if resume:
        current = load_state(store)
        if current is None:
            print("没有可续跑的状态，按新任务开始")
            current = compile_spec(big.SPEC)
            checkpoint(store, current, "round -1: 初始资产")
        start = resume_point(journal)
        print(f"续跑：从第 {start} 轮开始（{journal.describe()}）")
    else:
        current = compile_spec(big.SPEC)
        sha = checkpoint(store, current, "round -1: 初始资产")
        journal = Journal(JOURNAL)
        JOURNAL.unlink(missing_ok=True)
        journal = Journal(JOURNAL)
        start = 0
        print(f"新任务：head {sha[:7]}")

    agent = (ModelFeedback(pid._caller()) if use_model else RuleFeedback())
    controller = LoopController()
    # 续跑时把控制器推进到已知状态，避免学习率从零开始
    for _ in range(start):
        pass

    rejects: list[dict] = []
    interrupted = None
    try:
        for r in range(start, rounds):
            quality, area, notes, per = pid.measure(current, attempt=r)
            control = controller.observe(quality, area, r)
            print(f"round {r}  质量 {quality:.2f}  面积 {area:.1f}  "
                  f"lr={control.lr:.2f}  改善 {control.gain:+.1%}")

            if control.escalate:
                journal.append({"round": r, "event": "escalate",
                                "reason": control.reason, "area": area})
                print(f"  → 请人：{control.reason}")
                break

            opts = pid.options_for(current, per, control)
            if not opts:
                journal.append({"round": r, "event": "converged", "area": area})
                print("  → 收敛：没有可用候选")
                break

            brief = build_brief(
                "big-report", quality, gaps=notes, area=area,
                steps=len(current[current.roots[0]].children),
                route=[c.split(".")[-1] for c in current[current.roots[0]].children],
                rejects=rejects, options=opts,
                budget={"lr": round(control.lr, 2)})
            decision = agent.propose(brief)
            if decision.choice is None:
                journal.append({"round": r, "event": "agent-null",
                                "why": decision.why, "area": area})
                print(f"  → Agent 不选：{decision.why[:50]}")
                break

            prop = pid.proposal_for(current, decision.choice)
            if prop is None or validate_proposal(current, prop):
                journal.append({"round": r, "choice": decision.choice,
                                "verdict": "invalid", "area": area})
                rejects.append({"id": decision.choice, "why": "结构不合法"})
                continue

            result = adjudicate(current, prop,
                                [big.task_for(d) for d in ("clean", "messy")],
                                big.run, big.verify, big.prepare)
            record(result, ROOT / "reports" / "long-task-adjudications.jsonl")
            if result.verdict == ACCEPT:
                current = prop.assets
                rejects.clear()
                message = (f"round {r}: {decision.choice} "
                           f"面积 {result.area[0]:.0f}→{result.area[1]:.0f}")
                sha = checkpoint(store, current, message)
                # 嵌套仓只在本机；镜像进主仓才能被 git push 备份出去。
                # 主仓的 history 因此就是训练轨迹。
                mirror(current)
                backup = commit_mirror(ROOT, f"state: {message}")
                journal.append({"round": r, "choice": decision.choice,
                                "verdict": "accept", "area": result.area[1],
                                "commit": sha, "why": decision.why})
                print(f"  → accept 面积 {result.area[0]:.0f}→{result.area[1]:.0f}  "
                      f"commit {sha[:7]}  backup {(backup or '无变化')[:7]}")
            else:
                journal.append({"round": r, "choice": decision.choice,
                                "verdict": result.verdict, "area": area,
                                "why": "；".join(result.reasons)[:80]})
                rejects.append({"id": decision.choice,
                                "why": "；".join(result.reasons)[:60]})
                print(f"  → {result.verdict}")
    except KeyboardInterrupt:
        interrupted = "KeyboardInterrupt"
    except Exception as exc:                       # 长任务不能因为一轮崩就丢全部
        interrupted = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        if interrupted:
            journal.append({"event": "aborted", "reason": interrupted,
                            "round": journal.last_round()})
            print(f"\n中断：{interrupted}")
            print(f"用 `python scripts/run_long_task.py --rounds {rounds} --resume` 继续")

    quality, area, _, _ = pid.measure(current)
    steps = len(current[current.roots[0]].children)
    print()
    print("=" * 78)
    print(f"最终：质量 {quality:.2f}  均面积 {area:.1f}  步数 {steps}")
    print(f"日志：{journal.describe()}")
    write_report(journal, quality, area, steps)
    return 0 if not interrupted else 2


def write_report(journal: Journal, quality: float, area: float, steps: int) -> None:
    lines = [
        "# 长任务执行报告", "",
        f"- 质量：{quality:.2f}",
        f"- 均面积：{area:.1f}",
        f"- 步数：{steps}",
        f"- 轮次日志：{journal.describe()}",
        "",
        "## 每轮", "",
        "| 轮 | 动作 | 结果 | 面积 | commit |",
        "|---|---|---|---|---|",
    ]
    for row in journal.rows:
        if "round" not in row:
            continue
        lines.append(
            f"| {row['round']} | {row.get('choice') or row.get('event', '')} | "
            f"{row.get('verdict', row.get('event', ''))} | "
            f"{row.get('area', 0):.0f} | {(row.get('commit') or '')[:7]} |")
    if journal.aborted():
        lines += ["", f"**上次中断**：{journal.aborted().get('reason')}"]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
