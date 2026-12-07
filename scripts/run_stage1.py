"""stage1 批处理（硬入口）。逻辑在 `eel/stage.py`，这里只是壳。

保留这个脚本是为了"直接跑脚本"的习惯；软入口（`eel/softentry.py` + skill）
走的是**同一份实现**，不会出现"命令行能跑、skill 行为不同"的分裂。

```bash
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --limit 4
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --resume
```
"""

import io
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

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
                  toolbox_factory=skill_toolbox)

    limit = int(arg("--limit", "0") or 0)
    resume = "--resume" in sys.argv
    if resume:
        print(f"续跑：跳过已完成的 {len(batch.done_ids())} 个")

    started = time.time()
    rows = batch.run(limit=limit, resume=resume,
                     on_row=lambda r: print(
                         f"  {r.task_id:18s} {r.status:9s} steps={r.steps:2d} "
                         f"area={r.area:5d} {r.seconds:.2f}s"
                         + (f"  {r.note}" if r.note else ""), flush=True))
    path = batch.write_report(REPORT)

    counts: dict[str, int] = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    print()
    print(f"完成 {len(rows)} 个，用时 {time.time() - started:.1f}s")
    print(f"状态：{counts}")
    print(f"报告：{path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
