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
from .isolation import Sandbox, create as create_sandbox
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
                "state": {"phase": self.task_class, "workdir": str(self.workdir)}}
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
        if workdir_raw:
            given = Path(workdir_raw).expanduser().resolve()
            if given != workdir.resolve():
                ignored = str(given)

    contract = contract_from_task(raw) or None
    return TaskSpec(id=task_id, task_class=task_class, done=raw["done"],
                    workdir=workdir, intent=str(raw.get("intent") or ""),
                    max_steps=int(raw.get("max_steps") or 12),
                    acceptance=dict(raw.get("acceptance") or {}),
                    meta={"contract": contract, "ignored_workdir": ignored}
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


def run(raw: dict[str, Any], assets, toolbox, *,
        sandbox_root: Path | str | None = None, attempt: int = 0,
        runner_cls=Runner) -> Outcome:
    """唯一入口：校验 → 沙箱 → 执行 → 四态映射。

    拒绝发生在**执行之前**：任务定义不合法时不会留下任何产物。
    """
    try:
        spec, sandbox = parse(raw, sandbox_root=sandbox_root, attempt=attempt)
    except TaskError as exc:
        return Outcome(task_id=str(raw.get("id") or "?"), status="refused",
                       detail={"reason": str(exc)})

    task = spec.to_task()
    if sandbox is not None:
        task["state"] = sandbox.guard(task["state"])

    result: RunResult = runner_cls(assets, toolbox).run(task, max_steps=spec.max_steps)
    status = STATUS[bool(result.success)]
    return Outcome(task_id=spec.id, status=status, steps=result.steps,
                   area=result.area, success=bool(result.success),
                   detail={"outcome": getattr(result, "outcome", ""),
                           "route": getattr(result, "route", ""),
                           "workdir": str(spec.workdir)})
