"""stage1 任务启动器：一条命令跑一批任务，可中断、可续跑、留痕。

这是"单独起会话执行任务"的那个入口。它做的事很少，但每件都是必需的：

| 事 | 为什么必需 |
|---|---|
| 逐任务建沙箱 | 任务之间不共享可写目录（C15） |
| 每个任务带看门狗 | 不打断，就必须保证能停（C21） |
| 每步带单步超时 | 全局超时一定两头不讨好（C22） |
| 失败入库 | 失败样本本身是产出 |
| 结果逐行落盘 + 可续跑 | 几百个任务不能因为第 57 个崩了重来 |
| 结束后给汇总 | 回答"哪类任务在卡" |

用法：

```bash
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --limit 4
python scripts/run_stage1.py --tasks tasks/stage1.jsonl --resume
```
"""

import io
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.spec import compile_spec, load_specs  # noqa: E402
from eel.taskentry import run as run_task  # noqa: E402
from eel.watchdog import Budget, failure_summary  # noqa: E402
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


def load_tasks(path: Path) -> list[dict]:
    tasks = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            tasks.append(json.loads(line))
    return tasks


def done_ids() -> set[str]:
    if not RESULTS.exists():
        return set()
    out = set()
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("status") in ("done", "refused", "failed", "abandoned",
                                 "archived"):
            out.add(row["task_id"])
    return out


def all_rows() -> list[dict]:
    """报告要基于**全部历史**，不只看本批——否则续跑一次就把报告清零。"""
    if not RESULTS.exists():
        return []
    out = []
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def write_report(rows: list[dict]) -> None:
    rows = rows if rows else all_rows()
    by_status = Counter(r["status"] for r in rows)
    by_class: dict[str, Counter] = {}
    for r in rows:
        by_class.setdefault(r.get("task_class", "?"), Counter())[r["status"]] += 1

    lines = ["# stage1 执行报告", "",
             f"- 任务数：{len(rows)}",
             f"- 状态分布：{dict(by_status)}",
             f"- 失败库：{failure_summary(FAILURES)}",
             "",
             "## 按任务类", ""]
    for cls, counter in sorted(by_class.items()):
        lines.append(f"- {cls}: {dict(counter)}")
    lines += ["", "## 逐任务", "",
              "| 任务 | 状态 | 步数 | 面积 | 备注 |", "|---|---|---|---|---|"]
    for r in rows:
        note = r.get("watchdog") or r.get("reason") or ""
        lines.append(f"| {r['task_id']} | {r['status']} | {r.get('steps', 0)} "
                     f"| {r.get('area', 0)} | {str(note)[:40]} |")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    tasks_path = Path(arg("--tasks", str(ROOT / "tasks" / "stage1.jsonl")))
    limit = int(arg("--limit", "0") or 0)
    resume = "--resume" in sys.argv

    if not tasks_path.exists():
        print(f"没有任务清单：{tasks_path}\n先跑 scripts/make_stage1_tasks.py")
        return 2

    tasks = load_tasks(tasks_path)
    skip = done_ids() if resume else set()
    if resume:
        tasks = [t for t in tasks if t["id"] not in skip]
        print(f"续跑：跳过已完成的 {len(skip)} 个")
    if limit:
        tasks = tasks[:limit]

    specs = {s.id: s for s in load_specs(ROOT / "specs" / "skills")}
    assets = compile_spec(specs["xlsx-report"])
    toolbox = skill_toolbox()
    budget = Budget(max_steps=12, max_seconds=120, max_idle=4)

    print(f"开始：{len(tasks)} 个任务，资产 {len(assets.assets)} 条")
    started = time.time()
    rows: list[dict] = []
    for n, task in enumerate(tasks, 1):
        t0 = time.time()
        outcome = run_task(task, assets, toolbox, sandbox_root=SANDBOX,
                           budget=budget, failure_log=FAILURES)
        row = {"task_id": outcome.task_id, "task_class": task.get("task_class"),
               "status": outcome.status, "steps": outcome.steps,
               "area": outcome.area, "seconds": round(time.time() - t0, 2),
               "watchdog": outcome.detail.get("watchdog", ""),
               "reason": outcome.detail.get("reason", "")}
        rows.append(row)
        with RESULTS.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"  [{n}/{len(tasks)}] {row['task_id']:18s} {row['status']:9s} "
              f"steps={row['steps']:2d} area={row['area']:5d} {row['seconds']}s"
              + (f"  {row['watchdog']}" if row["watchdog"] else ""))

    write_report(all_rows())
    print()
    print(f"完成 {len(rows)} 个，用时 {time.time() - started:.1f}s")
    print(f"状态：{dict(Counter(r['status'] for r in rows))}")
    print(f"报告：{REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
