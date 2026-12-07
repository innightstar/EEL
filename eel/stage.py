"""批量执行：任务清单 → 逐任务跑 → 留痕 → 汇总。

这一层是**编排**，不是能力：真正的执行在 `taskentry`（校验+沙箱）、
`watchdog`（活性保证）、`runner`（单步超时）。

它存在的理由是有两个入口要用它：
- 硬入口 `scripts/run_stage1.py`（命令行）
- 软入口 `eel/softentry.py`（skill 形式，交给 agent 按语义调用）

一份实现两个壳，避免"命令行能跑但 skill 调用行为不同"这种分裂。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .spec import compile_spec, load_specs
from .taskentry import run as run_task
from .watchdog import Budget, failure_summary

TERMINAL = ("done", "refused", "failed", "abandoned", "archived")


@dataclass
class Row:
    task_id: str
    task_class: str
    status: str
    steps: int = 0
    area: int = 0
    seconds: float = 0.0
    note: str = ""
    # 自述（status）与独立验收（accept）必须分开记（C6）。
    # None = 这个任务没有验收器，不要把它算成"通过"。
    accept: bool | None = None
    why: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "task_class": self.task_class,
                "status": self.status, "steps": self.steps,
                "area": self.area, "seconds": round(self.seconds, 2),
                "watchdog": self.note if self.note else "",
                "accept": self.accept, "why": self.why}


@dataclass
class Batch:
    tasks_path: Path | str
    sandbox_root: Path | str
    results: Path | str
    failures: Path | str
    spec_id: str = "xlsx-report"
    specs_dir: Path | str = "specs/skills"
    budget: Budget = field(default_factory=lambda: Budget(
        max_steps=12, max_seconds=120, max_idle=4))
    toolbox_factory: Any = None
    # 独立验收：接收任务 dict，返回 (ok, why)。不给就是"没验收"，不是"通过"。
    verify: Any = None

    # ---- 任务清单 ----
    def tasks(self) -> list[dict[str, Any]]:
        path = Path(self.tasks_path)
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
        return out

    def done_ids(self) -> set[str]:
        path = Path(self.results)
        if not path.exists():
            return set()
        out: set[str] = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("status") in TERMINAL:
                out.add(str(row.get("task_id")))
        return out

    def history(self) -> list[Row]:
        path = Path(self.results)
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            accept = raw.get("accept")
            rows.append(Row(task_id=str(raw.get("task_id")),
                            task_class=str(raw.get("task_class", "")),
                            status=str(raw.get("status", "")),
                            steps=int(raw.get("steps") or 0),
                            area=int(raw.get("area") or 0),
                            seconds=float(raw.get("seconds") or 0),
                            note=str(raw.get("watchdog") or ""),
                            accept=None if accept is None else bool(accept),
                            why=str(raw.get("why") or "")))
        return rows

    # ---- 执行 ----
    def _toolbox(self):
        """工具箱由调用方注入——框架里不许出现具体领域工具（C 系列隔离）。

        没有注入就报错，而不是偷偷 import 一个默认的：
        默认值会让框架偷偷依赖某个域，换域时行为会变。
        """
        if self.toolbox_factory is None:
            raise RuntimeError("Batch 需要 toolbox_factory（工具箱由域侧注入）")
        return self.toolbox_factory()

    def _assets(self):
        specs = {s.id: s for s in load_specs(self.specs_dir)}
        if self.spec_id not in specs:
            raise KeyError(f"没有技能声明 {self.spec_id}")
        return compile_spec(specs[self.spec_id])

    def run(self, *, limit: int = 0, resume: bool = False,
            on_row=None) -> list[Row]:
        tasks = self.tasks()
        if resume:
            skip = self.done_ids()
            tasks = [t for t in tasks if str(t.get("id")) not in skip]
        if limit:
            tasks = tasks[:limit]
        if not tasks:
            return []

        assets = self._assets()
        toolbox = self._toolbox()
        rows: list[Row] = []
        for task in tasks:
            started = time.time()
            outcome = run_task(task, assets, toolbox,
                               sandbox_root=self.sandbox_root,
                               budget=self.budget,
                               failure_log=self.failures)
            accept, why = (None, "")
            if self.verify is not None and outcome.status == "done":
                # 产物在沙箱里，不在任务源目录——验收必须看对地方
                workdir = outcome.detail.get("workdir") or task["state"]["workdir"]
                try:
                    accept, why = self.verify(task, workdir)
                except Exception as exc:      # 验收器自己崩了，不能算通过
                    accept, why = False, f"验收器异常：{type(exc).__name__}: {exc}"
            row = Row(task_id=outcome.task_id,
                      task_class=str(task.get("task_class", "")),
                      status=outcome.status, steps=outcome.steps,
                      area=outcome.area, seconds=time.time() - started,
                      note=str(outcome.detail.get("watchdog")
                               or outcome.detail.get("reason") or ""),
                      accept=accept, why=str(why))
            rows.append(row)
            Path(self.results).parent.mkdir(parents=True, exist_ok=True)
            with Path(self.results).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row.to_dict(), ensure_ascii=False) + "\n")
            if on_row:
                on_row(row)
        return rows

    # ---- 状态 ----
    def status(self) -> dict[str, Any]:
        rows = self.history()
        counts: dict[str, int] = {}
        for r in rows:
            counts[r.status] = counts.get(r.status, 0) + 1
        by_class: dict[str, dict[str, int]] = {}
        for r in rows:
            bucket = by_class.setdefault(r.task_class, {})
            bucket[r.status] = bucket.get(r.status, 0) + 1
        measured = [r for r in rows if r.accept is not None]
        mismatched = [r for r in measured
                      if r.status == "done" and r.accept is False]
        return {"total": len(rows), "by_status": counts, "by_class": by_class,
                "failures": failure_summary(self.failures),
                "pending": len(self.tasks()) - len(self.done_ids()),
                "measured": len(measured),
                "accepted": sum(1 for r in measured if r.accept),
                "mismatched": len(mismatched)}

    def report_markdown(self) -> str:
        s = self.status()
        lines = ["# stage1 执行报告", "",
                 f"- 任务总数：{s['total']}（待跑 {s['pending']}）",
                 f"- 状态分布：{s['by_status']}",
                 f"- 独立验收：测了 {s['measured']} 个，通过 "
                 f"{s['accepted']} 个，**自述通过但验收失败 {s['mismatched']} 个**",
                 f"- 失败库：{s['failures']}", "", "## 按任务类", ""]
        for cls, counter in sorted(s["by_class"].items()):
            lines.append(f"- {cls}: {counter}")
        lines += ["", "## 逐任务", "",
                  "| 任务 | 自述 | 独立验收 | 步数 | 面积 | 备注 |",
                  "|---|---|---|---|---|---|"]
        for r in self.history():
            verdict = {None: "未测", True: "通过",
                       False: "失败"}[r.accept]
            lines.append(f"| {r.task_id} | {r.status} | {verdict} | {r.steps} "
                         f"| {r.area} | {r.note[:30] or r.why[:30]} |")
        return "\n".join(lines) + "\n"

    def write_report(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.report_markdown(), encoding="utf-8")
        return target
