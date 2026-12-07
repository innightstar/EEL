"""生成 stage1 的任务包：每个任务一个目录、一份输入、一条判据。

任务定义只写**最小的四要素**（id / task_class / done / state.workdir），
其余交给 `taskentry` 校验。这样任务包本身不会因为字段演进失效。
"""

import csv
import io
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TASKS_DIR = ROOT / "tasks" / "stage1"
MANIFEST = ROOT / "tasks" / "stage1.jsonl"

# 三类数据形态：干净 / 有脏行 / 有重复键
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
    print(f"生成 {len(rows)} 个任务 → {MANIFEST}")
    for r in rows[:3]:
        print(f"  {r['id']:16s} {r['task_class']}  {r['state']['workdir']}")


if __name__ == "__main__":
    main()
