"""任务隔离：每次执行一个干净的沙箱，绝不共享可写状态。

现状的问题（在 `run_toolchains.py` / `run_scale.py` 里都有）：多个任务写同一个
`runs/<family>/<dataset>` 目录，靠"先删后建"来保证干净。这在串行时没事，
一旦并行或中途失败就会互相污染，而且**污染是静默的**——产物看起来正常，
只是混进了上一次的数据。

三条规矩：

1. **每个 (任务, 尝试) 一个独立目录**，路径里带 id 和尝试号，不靠清理保证干净；
2. **写操作必须落在沙箱内**：工具拿到 `workdir` 后如果写到外面，直接拒绝；
3. **能检出逃逸**：执行结束后可以扫描沙箱，列出"不是这次产生的文件"。

第 3 条是给"并行跑一百个任务"准备的——到时候你没法靠人眼判断谁写了谁。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class Sandbox:
    """一个任务的执行沙箱。"""

    root: Path                 # 沙箱根（所有任务都在其下）
    task_id: str
    attempt: int
    workdir: Path
    created: list[str] = field(default_factory=list)   # 初始化时已存在的文件

    def describe(self) -> str:
        return f"{self.task_id}#{self.attempt} → {self.workdir}"

    # ---- 路径守卫 ----
    def resolve(self, path: str | Path) -> Path:
        """把路径解析到**本任务的 workdir**内，越界就抛错。

        边界是 workdir 而不是 root——只要求"在 root 内"太松了：
        `../other_task` 也在 root 内，但它属于别的任务。
        """
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.workdir / candidate
        resolved = candidate.resolve()
        base = self.workdir.resolve()
        try:
            resolved.relative_to(base)
        except ValueError:
            raise PermissionError(
                f"路径越界：{resolved} 不在本任务沙箱 {base} 内") from None
        return resolved

    def guard(self, state: dict[str, Any]) -> dict[str, Any]:
        """把 state['workdir'] 钉死在沙箱里，返回可直接交给工具的状态。"""
        pinned = dict(state)
        pinned["workdir"] = str(self.resolve(pinned.get("workdir") or self.workdir))
        return pinned

    # ---- 逃逸检测 ----
    def snapshot(self) -> set[str]:
        """workdir 下的文件（posix 分隔符，跨平台可比）。"""
        return {p.relative_to(self.workdir).as_posix()
                for p in self.workdir.rglob("*") if p.is_file()}

    def mark_clean(self) -> None:
        self.created = sorted(self.snapshot())

    def leaks(self) -> list[str]:
        """本次执行之外出现的文件（可能来自别的任务）。"""
        now = self.snapshot()
        return sorted(now - set(self.created))


def create(root: Path | str, task_id: str, attempt: int = 0,
           fresh: bool = True) -> Sandbox:
    """建沙箱。`fresh=True` 时清空该 (任务, 尝试) 的旧目录。

    注意清除范围只到 `root/<task>/<attempt>`，**不会**动 `root` 下别的任务。
    """
    base = Path(root)
    safe_id = SAFE.sub("_", task_id) or "task"
    workdir = base / safe_id / f"a{attempt:03d}"
    if fresh and workdir.exists():
        for p in sorted(workdir.rglob("*"), reverse=True):
            try:
                p.chmod(0o666)
            except OSError:
                pass
        import shutil

        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    box = Sandbox(root=base, task_id=safe_id, attempt=attempt, workdir=workdir)
    box.mark_clean()
    return box


def manifest(box: Sandbox, extra: dict[str, Any] | None = None) -> Path:
    """把沙箱的元信息写进仓，供事后追溯（谁、什么时候、第几次尝试）。"""
    path = box.workdir / "_sandbox.json"
    payload = {"task_id": box.task_id, "attempt": box.attempt,
               "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "workdir": str(box.workdir)}
    payload.update(extra or {})
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return path


def check_no_cross_talk(sandboxes: Iterable[Sandbox]) -> list[str]:
    """检查多个沙箱之间没有重叠的可写目录。并行前调用。"""
    seen: dict[Path, str] = {}
    problems: list[str] = []
    for box in sandboxes:
        resolved = box.workdir.resolve()
        for existing, label in seen.items():
            if resolved == existing or existing in resolved.parents \
                    or resolved in existing.parents:
                problems.append(f"{label} 与 {box.describe()} 目录重叠")
        seen[resolved] = box.describe()
    return problems
