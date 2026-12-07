"""stage1 批处理（硬入口）。逻辑在 `eel/stage.py`，这里只是壳。

保留这个脚本是为了"直接跑脚本"的习惯；软入口（`eel/softentry.py` + skill）
走的是**同一份实现**，不会出现"命令行能跑、skill 行为不同"的分裂。

```bash
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --limit 4
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --resume
```
"""

import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checks.golden import compare_with  # noqa: E402
from eel.stage import Batch  # noqa: E402
from eel.watchdog import Budget  # noqa: E402
from skills.xlsx_tools import skill_toolbox  # noqa: E402

RESULTS = ROOT / "reports" / "stage1.jsonl"
REPORT = ROOT / "reports" / "stage1.md"
SANDBOX = ROOT / "runs" / "stage1"
FAILURES = ROOT / "runs" / "stage1" / "failures.jsonl"


def arg(name: str, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


def verifier(task: dict, workdir):
    """独立验收：基准在任务目录，产物在沙箱目录——两个地方都要看。

    `golden.json` 是生成任务时冻结的，只读；产物是这次跑出来的。
    把两者搞混（拿任务目录去找 report.xlsx）会让验收恒失败，第一版就这么错了。
    """
    source = Path(task["state"]["workdir"])
    golden_path = source / "golden.json"
    if not golden_path.exists():
        return None, "没有冻结基准，未验收"
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    return compare_with(golden, Path(workdir))


def main() -> int:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    tasks = Path(arg("--tasks", str(ROOT / "tasks" / "stage1.jsonl")))
    if not tasks.exists():
        print(f"没有任务清单：{tasks}\n先跑 scripts/make_stage1_tasks.py")
        return 2

    batch = Batch(tasks_path=tasks, sandbox_root=SANDBOX, results=RESULTS,
                  failures=FAILURES, spec_id="xlsx-report",
                  specs_dir=ROOT / "specs" / "skills",
                  budget=Budget(max_steps=12, max_seconds=120, max_idle=4),
                  toolbox_factory=skill_toolbox,
                  verify=verifier)

    limit = int(arg("--limit", "0") or 0)
    resume = "--resume" in sys.argv
    if resume:
        print(f"续跑：跳过已完成的 {len(batch.done_ids())} 个")

    def show(r) -> None:
        mark = {None: "未测", True: "✓", False: "✗"}[r.accept]
        print(f"  {r.task_id:18s} {r.status:9s} {mark} steps={r.steps:2d} "
              f"area={r.area:5d} {r.seconds:.2f}s"
              + (f"  {r.note or r.why}" if (r.note or r.why) else ""), flush=True)

    started = time.time()
    rows = batch.run(limit=limit, resume=resume, on_row=show)
    path = batch.write_report(REPORT)

    counts: dict[str, int] = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    print()
    print(f"完成 {len(rows)} 个，用时 {time.time() - started:.1f}s")
    print(f"自述：{counts}")
    s = batch.status()
    print(f"独立验收：测了 {s['measured']}，通过 {s['accepted']}，"
          f"自述通过但验收失败 {s['mismatched']}")
    print(f"报告：{path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
