"""生成 stage1 的任务包：每个任务一个目录、一份输入、**一份冻结基准**。

任务定义只写最小四要素（id / task_class / done / state.workdir），
但 `done` 只回答"任务自己做完了吗"。**做得对不对**要靠冻结基准逐格对照，
所以每个任务目录里同时写一份 `golden.json`——在生成时算一次，之后只读。

这是 C5 的可执行版本：基准不能每次跑都重算，否则实现和期望会一起漂。
"""

import csv
import io
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_golden import reference_report, reference_rows  # noqa: E402

TASKS_DIR = ROOT / "tasks" / "stage1"
MANIFEST = ROOT / "tasks" / "stage1.jsonl"

SHAPES = {
    "clean": [["east", "a", "2", "10"], ["east", "b", "1", "30"],
              ["west", "a", "5", "10"], ["north", "c", "3", "7"]],
    "dirty": [["east", "a", "2", "10"], ["east", "b", "", "30"],
              ["west", "a", "x", "10"], ["west", "b", "4", "5"],
              ["north", "c", "3", "7"]],
    "dupes": [["east", "a", "2", "10"], ["east", "a", "9", "9"],
              ["west", "b", "4", "5"], ["west", "b", "1", "1"]],
}


def write_input(target: Path, shape: str) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with (target / "sales.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["region", "product", "qty", "price"])
        writer.writerows(SHAPES[shape])


def write_golden(target: Path, shape: str) -> None:
    rows = SHAPES[shape]
    golden = {"sheets": reference_report(reference_rows(rows))}
    (target / "golden.json").write_text(
        json.dumps(golden, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    if TASKS_DIR.exists():
        for p in TASKS_DIR.rglob("*"):
            try:
                p.chmod(0o666)
            except OSError:
                pass
        shutil.rmtree(TASKS_DIR, ignore_errors=True)

    rows = []
    for shape in SHAPES:
        for i in range(2):
            task_id = f"rpt-{shape}-{i:02d}"
            workdir = TASKS_DIR / task_id
            write_input(workdir, shape)
            write_golden(workdir, shape)      # 冻结基准：只读，之后不再重算
            rows.append({
                "id": task_id,
                "task_class": "xlsx-report",
                "done": "report exists",
                "intent": f"把 {shape} 形态的销售数据做成两页报表",
                "max_steps": 12,
                "state": {"workdir": str(workdir)},
            })

    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")
    print(f"生成 {len(rows)} 个任务（含冻结基准）→ {MANIFEST}")


if __name__ == "__main__":
    main()
