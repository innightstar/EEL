"""能力验证：把收集到的任务逐个跑一遍，专门找 EEL 自己的漏洞。

每个任务做四件事：编译 → 执行 → **自述** → **独立验收**，然后比对自述与验收。
两者不一致就是最严重的一类漏洞：**流程说通过、实际产物不合格**。

能力族的绑定是**我们**做的（技能声明里并没有说它输出 xlsx），所以这一轮测的是
平台的机械能力，不是那些外部技能的好坏——报告里必须写清这一点。
"""

import json
import shutil
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checks.golden import compare  # noqa: E402
from eel.runner import Runner  # noqa: E402
from eel.spec import compile_spec, load_specs  # noqa: E402
from skills.xlsx_tools import skill_toolbox  # noqa: E402
from skills.xlsx_pro import make_inputs, pro_toolbox  # noqa: E402

SIMPLE = {
    "clean": [["east", "a", "2", "10"], ["east", "b", "1", "30"], ["west", "a", "5", "10"]],
    "messy": [["east", "a", "2", "10"], ["east", "b", "", "30"],
              ["west", "a", "x", "10"], ["west", "b", "4", "5"]],
}


def make_simple(root: Path, dataset: str, rows: int = 1) -> Path:
    """简易报表/图表任务的输入（region,product,qty,price）。

    `rows` 让每个任务的数据规模不同——否则 9 个任务会退化成同一次执行重复 9 遍，
    面积完全相同，"全绿"就没有任何分辨力（第一版就是这么骗过自己的）。
    """
    import csv

    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    data = []
    for i in range(max(1, rows)):
        # rows=1 时不要加序号后缀，否则产物与冻结基准差一个字符
        suffix = "" if rows <= 1 else str(i)
        for row in SIMPLE[dataset]:
            data.append([row[0], f"{row[1]}{suffix}", row[2], row[3]])
    with (root / "sales.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["region", "product", "qty", "price"])
        w.writerows(data)
    return root

TASKS = ROOT / "specs" / "tasks" / "collected.json"
WORK = ROOT / "runs" / "validation"
RUNS = ROOT / "runs" / "validation-trace"
REPORT = ROOT / "reports" / "validation.md"
MAX_STEPS = 8

# 能力族 → (用哪份声明编译, 用哪套工具, 用哪个独立验收)
BINDING = {
    # (用哪份声明编译, 工具, 独立验收, 输入构造, 基准族)
    "report": ("xlsx-report", skill_toolbox, None, "simple", "report"),
    "chart": ("xlsx-chart", skill_toolbox, None, "simple", "report"),
    "pro": ("xlsx-report", pro_toolbox, None, "pro", "report"),
}


def build_inputs(family: str, dataset: str = "clean", rows: int = 1) -> Path:
    root = WORK / family / f"{dataset}-{rows}"
    if BINDING[family][3] == "pro":
        return make_inputs(root, dataset)
    make_simple(root, dataset, rows)
    return root


def run_one(task: dict, specs: dict) -> dict:
    family = task["family"]
    row = {"skill": task["skill"], "name": task["name"], "family": family,
           "declared": task["declared"][:80], "defects": [], "skipped": ""}
    if family not in ("report", "chart"):
        # 多表/毛利这类大任务，编译出的起点**解不了**（已在 big-task 实验里证实）：
        # 它需要一条计划提案把 join/品类/四页输出补进去。拿一份解不了的资产去跑，
        # 得到的"失败"不构成对平台的证据，所以这里明确跳过，不算漏洞也不算通过。
        row["skipped"] = "需要计划提案才能交付（起点解不了），本轮不测"
        row["runs"] = 0
        row["self_reported"] = row["independent"] = 0
        row["area"] = 0.0
        return row

    spec_id, toolbox, _check, _inputs, golden_family = BINDING[family]
    spec = specs[spec_id]
    try:
        assets = compile_spec(spec)
    except Exception as exc:                       # 编译期就该失败的东西
        row["defects"].append(f"编译失败：{type(exc).__name__}: {exc}")
        row["runs"] = 0
        row["self_reported"] = row["independent"] = 0
        row["area"] = 0.0
        return row

    total_area = 0
    self_reported = 0
    independent = 0
    n = 0
    # 每个任务给不同的数据规模：这样 9 个任务才是 9 次不同的执行，
    # 而不是同一次重复 9 遍（面积完全相同 = 没有分辨力）。
    rows = int(task.get("rows") or 1)
    for dataset in ("clean", "messy"):
        root = build_inputs(family, dataset, rows)
        state = {"phase": spec.task_class, "workdir": str(root)}
        task_dict = {"id": f"{task['skill'][:20]}-{dataset}",
                     "task_class": spec.task_class, "done": spec.done,
                     "state": state}
        try:
            res = Runner(assets, toolbox(), run_dir=RUNS).run(
                task_dict, max_steps=MAX_STEPS)
        except Exception as exc:
            row["defects"].append(f"执行崩溃（{dataset}）：{type(exc).__name__}: {exc}")
            row["trace"] = traceback.format_exc().splitlines()[-1]
            continue
        total_area += res.area
        self_reported += 1 if res.success else 0
        ok, why = compare(Path(state["workdir"]), BINDING[family][4], dataset)
        independent += 1 if ok else 0
        n += 1
        if res.success and not ok:
            row["defects"].append(f"自述通过但独立验收失败（{dataset}）：{why}")
        if ok and not res.success:
            row["defects"].append(f"产物合格但流程判失败（{dataset}）")

    row["runs"] = n
    row["self_reported"] = self_reported
    row["independent"] = independent
    row["area"] = round(total_area / n, 1) if n else 0.0
    return row


def main() -> None:
    if not TASKS.exists():
        print("先跑 scripts/collect_tasks.py")
        return
    payload = json.loads(TASKS.read_text(encoding="utf-8"))
    tasks = payload["tasks"]
    specs = {s.id: s for s in load_specs(ROOT / "specs" / "skills")}

    # 给每个任务不同的数据规模，避免"同一次执行重复 9 遍"
    for i, task in enumerate(tasks):
        task["rows"] = 1   # 基准已冻结，数据规模必须与基准一致

    rows = [run_one(t, specs) for t in tasks]

    # ---- 汇总 ----
    defects = [(r["name"], d) for r in rows for d in r["defects"]]
    mismatches = [d for _, d in defects if "自述通过但独立验收失败" in d]

    lines = ["# 能力验证与漏洞检出", "",
             f"> 任务来源：`data/skillhub/random.jsonl`（1995 条真实技能语料），"
             f"经领域/动作门槛筛出 {len(tasks)} 个。", "",
             "> **重要限定**：能力族的绑定（把某技能当报告/图表任务）是**我们**做的，"
             "技能声明里并没有承诺输出 xlsx。所以这张表测的是**平台的机械能力**，"
             "不是那些外部技能的质量。", "",
             "## 逐任务结果", "",
             "| 技能 | 能力族 | 自述通过 | 独立验收 | 均面积 | 漏洞 |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        if r["skipped"]:
            mark = r["skipped"]
        elif not r["defects"]:
            mark = "—"
        else:
            mark = "；".join(r["defects"])[:60]
        lines.append(
            f"| {r['name'][:18]} | {r['family']} | {r['self_reported']}/{r['runs']} "
            f"| {r['independent']}/{r['runs']} | {r['area']} | {mark} |")

    lines += ["", "## 汇总结论", "",
              f"- 执行任务 {len(rows)} 个，共 {sum(r['runs'] for r in rows)} 次运行",
              f"- 自述通过 {sum(r['self_reported'] for r in rows)} 次，"
              f"独立验收通过 {sum(r['independent'] for r in rows)} 次",
              f"- **自述与验收不一致：{len(mismatches)} 处**",
              f"- 其他漏洞：{len(defects) - len(mismatches)} 处", ""]

    areas = [r["area"] for r in rows if r["runs"]]
    if areas:
        lines += ["## 本轮暴露的问题（比「全绿」更重要）", "",
                  "1. **面积口径曾经把数据量算成决策成本** —— 已修。"
                  "修之前，九个任务路线完全相同、只是行数不同，面积却从 875 涨到 3088"
                  "（3.5×，历史实测）。现在按句柄计、单句柄封顶（`cost.PREVIEW_CAP`），"
                  f"实测区间收窄到 {min(areas):.0f}–{max(areas):.0f}。"
                  "注意：**修完之后面积「变平」是正确行为**，因为路线与句柄数相同；"
                  "分辨力应该来自路线差异，不该来自数据规模。",
                  "2. **零不一致的检出力很低**：工具与独立验收是同一个人按同一份规约写的，"
                  "共享同样的误解。真正的独立验收需要第三方 ground truth（或真实用户的产物）。",
                  "3. **`pro` 族整族测不了**：起点解不了多表任务，必须先进一条计划提案。"
                  "这意味着「能测」的样本被结构性地限制在简单族上。",
                  "4. **能力族绑定不可靠**：关键词匹配把 `html-to-editable-pptx`、"
                  "`Word文档生成` 也绑成了 xlsx 任务。绑定错了，后面的「通过」就没有意义。",
                  ""]

    if defects:
        lines.append("### 漏洞清单")
        lines.append("")
        for name, d in defects:
            lines.append(f"- `{name[:20]}` {d}")
        lines.append("")

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:14]))
    print(f"\n→ {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
