"""任务级入口：一个任务从"给进来"到"落成终局"的唯一通道。

## 现状的问题

类级入口有（`entry.py` 按 task_class 分流 serving/training/explore），
但**任务级没有契约**：每个脚本自己拼 task dict

```python
task = {"id": ..., "task_class": ..., "done": ..., "state": {"phase":..., "workdir":...}}
```

字段错了会在很深处才炸——我们已经踩过两次：
`KeyError: 'd'`（数据集名传错）和 `assets.roots[0]` IndexError（状态为空）。
错误信息都指向实现内部，而不是"你给的任务定义有问题"。

`eel/task.py` 里其实有个 `TaskContract`，但 `Runner` 从不使用它，
只直接读 `task["id"]` / `task["state"]` / `task.get("done")`。

## 这一层做什么

`parse` → `validate` → `run`。刻意做窄：

1. **解析要报具体字段**，不能让人猜；
2. **沙箱在入口处建**，工具拿到的 workdir 一定在本任务沙箱内；
3. **完成判据必须可解析**（`assertlang`），写不出就拒绝——不是运行到一半才发现；
4. 终局四态（done/refused/failed/abandoned）在入口处统一映射。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import assertlang
from .escape import Watch
from .isolation import Sandbox, create as create_sandbox
from .regress import archive_model
from .watchdog import Budget, Watchdog, record_failure
from .runner import Runner, RunResult
from .task import contract_from_task


class TaskError(Exception):
    """任务定义不合法。消息必须指出**哪个字段**、**怎么改**。"""


@dataclass
class TaskSpec:
    id: str
    task_class: str
    done: Any                       # assertlang 表达式
    workdir: Path
    intent: str = ""
    max_steps: int = 12
    acceptance: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_task(self) -> dict[str, Any]:
        """转成 `Runner` 认识的形状。"""
        task = {"id": self.id, "task_class": self.task_class,
                "done": self.done,
                # 必须是绝对路径：相对路径会被 sandbox.guard 再解析一次，
                # 拼成 <sandbox>/<相对路径>/... 这种双份路径
                "state": {"phase": self.task_class,
                          "workdir": str(Path(self.workdir).resolve())}}
        if self.acceptance:
            task["acceptance"] = self.acceptance
        return task


def parse(raw: dict[str, Any], *, sandbox_root: Path | str | None = None,
          attempt: int = 0) -> tuple[TaskSpec, Sandbox | None]:
    """把外部给的任务定义解析成 TaskSpec。不合法就抛 TaskError。"""
    if not isinstance(raw, dict):
        raise TaskError(f"任务定义必须是对象，收到 {type(raw).__name__}")

    missing = [k for k in ("id", "task_class", "done", "state") if k not in raw]
    if missing:
        raise TaskError(f"缺少必填字段：{missing}；"
                        f"最小形态：id / task_class / done / state.workdir")

    task_id = str(raw["id"]).strip()
    if not task_id:
        raise TaskError("id 不能为空")

    task_class = str(raw["task_class"]).strip()
    if not task_class:
        raise TaskError("task_class 不能为空——它决定走哪条路线")

    # 完成判据必须可解析，否则会在跑完之后才炸
    try:
        assertlang.parse(raw["done"])
    except Exception as exc:
        raise TaskError(f"done 不是合法的断言表达式：{exc}") from exc

    state = raw.get("state")
    if not isinstance(state, dict):
        raise TaskError("state 必须是对象")
    workdir_raw = state.get("workdir")

    # 两种模式，不能混：
    #   给了 sandbox_root → 由入口建目录，任务里的 workdir 被忽略（入口保证隔离）
    #   没给 sandbox_root → 调用方自己管目录，则 workdir 必填且必须存在
    sandbox: Sandbox | None = None
    ignored = ""
    if sandbox_root is None:
        if not workdir_raw:
            raise TaskError("state.workdir 缺失——没给 sandbox_root 时它必填")
        workdir = Path(workdir_raw).expanduser().resolve()
        if not workdir.exists():
            raise TaskError(f"workdir 不存在：{workdir}")
    else:
        sandbox = create_sandbox(sandbox_root, task_id, attempt=attempt)
        workdir = sandbox.workdir
        # 隔离不等于无视输入：任务自带的输入要**拷进**沙箱，任务在沙箱里跑。
        # 只拷文件不拷目录树之外的东西，且不跟随符号链接。
        if workdir_raw:
            given = Path(workdir_raw).expanduser().resolve()
            if given != workdir.resolve() and given.is_dir():
                import shutil

                base = workdir.resolve()
                # 护栏：沙箱根可能就在输入目录里（/tasks/x 与 /tasks/x/boxes），
                # 那样会把沙箱自己拷进自己，直接递归爆掉。
                skip = {base, Path(sandbox_root).resolve()}
                seeded: list[str] = []
                for src in given.iterdir():
                    try:
                        resolved = src.resolve()
                    except OSError:
                        continue
                    if resolved in skip or resolved in base.parents:
                        continue
                    try:
                        if src.is_file():
                            shutil.copy2(src, base / src.name)
                            seeded.append(src.name)
                        elif src.is_dir() and not any(
                                resolved in base.parents for _ in (0,)):
                            shutil.copytree(src, base / src.name,
                                            dirs_exist_ok=True)
                            seeded.append(src.name + "/")
                    except OSError:
                        continue
                ignored = f"seeded:{','.join(sorted(seeded))}"

    contract = contract_from_task(raw) or None
    return TaskSpec(id=task_id, task_class=task_class, done=raw["done"],
                    workdir=workdir, intent=str(raw.get("intent") or ""),
                    max_steps=int(raw.get("max_steps") or 12),
                    acceptance=dict(raw.get("acceptance") or {}),
                    meta={"contract": contract, "sandbox_source": ignored}
                    if (contract or ignored) else {}), sandbox


@dataclass
class Outcome:
    task_id: str
    status: str                 # done / refused / failed / abandoned
    steps: int = 0
    area: int = 0
    success: bool = False
    detail: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        return (f"{self.task_id}: {self.status}  steps={self.steps} "
                f"area={self.area}")


STATUS = {True: "done", False: "failed"}
ARCHIVED = "archived"       # 第五态：用户主动结束，但这次执行仍算训练材料


def _archive(spec, sandbox, assets, archive_dir, reason: str,
             trace_path=None) -> dict:
    """归档并跑任务回归训练。没有 trace 时也留记录（说明"这次没执行"）。"""
    base = Path(archive_dir) if archive_dir else (
        Path(sandbox.root) / "archive" if sandbox is not None
        else Path("runs") / "archive")
    if trace_path is None:
        record = {"task_id": spec.id, "task_class": spec.task_class,
                  "steps_ok": 0, "steps_bad": 0, "bad": [],
                  "provenance": "archive-regression", "candidate": None,
                  "merge": "", "error": "没有 trace（任务在开始前就被中止）",
                  "reason": reason}
        path = base / f"{spec.id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        import json
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        record["path"] = str(path)
        return record
    return archive_model(trace_path, assets, task_id=spec.id,
                         task_class=spec.task_class, out_dir=base)


def run(raw: dict[str, Any], assets, toolbox, *,
        sandbox_root: Path | str | None = None, attempt: int = 0,
        runner_cls=Runner, watch: Watch | None = None,
        archive_dir: Path | str | None = None,
        budget: Budget | None = None,
        failure_log: Path | str | None = None) -> Outcome:
    """唯一入口：校验 → 沙箱 →（检查逃生）→ 执行 →（检查逃生）→ 四态/归档。

    逃生出口在**可打断点**检查：任务开始前、任务结束后。
    真正的"跑到一半打断"需要 Runner 内部钩子，当前不做（见 escape.py 的说明）。
    """
    try:
        spec, sandbox = parse(raw, sandbox_root=sandbox_root, attempt=attempt)
    except TaskError as exc:
        return Outcome(task_id=str(raw.get("id") or "?"), status="refused",
                       detail={"reason": str(exc)})

    # ---- 可打断点 1：还没开始就喊停 ----
    early = watch.check() if watch is not None else None
    if early is not None:
        record = _archive(spec, sandbox, assets, archive_dir, early.reason)
        return Outcome(task_id=spec.id, status=ARCHIVED,
                       detail={"escape": early.describe(),
                               "regression": record})

    task = spec.to_task()
    if sandbox is not None:
        task["state"] = sandbox.guard(task["state"])

    # 活性保证：不打断的任务必须能自己结束。看门狗按预算兜底，
    # 卡住时记 abandoned 并落失败库（失败样本本身是产出）。
    wd = Watchdog(budget or Budget(max_steps=spec.max_steps)).start()
    try:
        runner = runner_cls(assets, toolbox, watchdog=wd)
    except TypeError:                     # 测试里的假 runner 可能不接受该参数
        runner = runner_cls(assets, toolbox)
    result: RunResult = runner.run(task, max_steps=spec.max_steps)

    # ---- 可打断点 2：跑完了但用户要归档 ----
    late = watch.check() if watch is not None else None
    if late is not None:
        record = _archive(spec, sandbox, assets, archive_dir, late.reason,
                          trace_path=getattr(result, "trace_path", None))
        return Outcome(task_id=spec.id, status=ARCHIVED, steps=result.steps,
                       area=result.area, success=bool(result.success),
                       detail={"escape": late.describe(),
                               "regression": record,
                               "would_be": STATUS[bool(result.success)]})

    status = STATUS[bool(result.success)]
    detail = {"outcome": getattr(result, "outcome", ""),
              "route": getattr(result, "route", ""),
              "workdir": str(spec.workdir)}

    if wd.stops:
        stop = wd.stops[-1]
        status = "abandoned"
        detail["watchdog"] = stop.describe()

    if status in ("failed", "abandoned"):
        log = Path(failure_log) if failure_log else (
            Path(sandbox.root) / "failures.jsonl" if sandbox is not None
            else Path("runs") / "failures.jsonl")
        record_failure(log, task_id=spec.id, reason=detail.get("watchdog")
                       or "task_failed", steps=result.steps, area=result.area,
                       trace=str(getattr(result, "trace_path", "")),
                       detail={"task_class": spec.task_class})

    return Outcome(task_id=spec.id, status=status, steps=result.steps,
                   area=result.area, success=bool(result.success), detail=detail)
