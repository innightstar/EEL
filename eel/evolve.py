"""EEL 自进化：给对话 Agent **受控的**修改权。

## 为什么不是"直接给写权限"

直接让它改仓库，等于三重风险同时打开：
1. 它可以改测试让测试通过；
2. 它可以改 L0 设定，把自己的约束删掉；
3. 改坏了没有回滚点，下一轮对话就开始错。

所以给的是一个**受控通道**，照 EEL 自己的进化逻辑来：

```
变异（在副本里改）→ 验收（跑测试）→ 落地（全绿才 commit）→ 可回滚
```

## 三条硬边界

| 边界 | 规则 |
|---|---|
| **工作区** | agent 只写 `runs/evolve/stage-<id>/` 的**副本**，永不直接碰活仓库 |
| **禁区** | `specs/eel-persona*.json` 与 `eel/persona.py` 不可改——那是监管层的宪法 |
| **验收** | 测试不全绿就**不落地**，副本留着给人看；落地后记进账本 |

## 账本

每次变异写一行 `runs/evolve/ledger.jsonl`：
谁提的、为什么、改了哪些文件、测试结果、commit、是否回滚。
失败样本也留着——那是"这条路线不成立"的证据。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 禁区：agent 不许改这些，改了就等于改自己的约束
FORBIDDEN = (
    "specs/eel-persona.json",
    "specs/eel-persona.v2-draft.json",
    "specs/eel-persona.history.jsonl",
    "eel/persona.py",
    "eel/evolve.py",          # 不许改自己的进化闸门
)

# 允许改的范围（白名单，不是黑名单——漏一项就少一个洞）
ALLOWED_PREFIXES = ("eel/", "scripts/", "tests/", "docs/", "reports/",
                    "README.md", "ARCHITECTURE.md", "CONFORMANCE.md",
                    "specs/skills/", "specs/timeouts.json")

SKIP_DIRS = {".git", "__pycache__", "runs", ".pytest_cache", "node_modules"}


@dataclass
class Proposal:
    id: str
    goal: str
    stage: Path
    created_at: str = ""
    allowed: bool = True
    reason: str = ""
    changed: list[str] = field(default_factory=list)
    tests_ok: bool = False
    test_output: str = ""
    test_attempts: int = 0
    commit: str = ""
    landed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "goal": self.goal, "allowed": self.allowed,
                "reason": self.reason, "changed": self.changed,
                "tests_ok": self.tests_ok, "commit": self.commit,
                "landed": self.landed, "created_at": self.created_at,
                "test_attempts": self.test_attempts,
                "test_tail": self.test_output[-800:]}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    return (proc.stdout or "") + (proc.stderr or "")


class Evolver:
    """在副本里变异，验收通过才落到活仓库。"""

    def __init__(self, repo: Path | str, python: str | None = None,
                 tests_dir: str = "tests") -> None:
        self.repo = Path(repo).resolve()
        self.python = python or sys.executable
        self.tests_dir = tests_dir
        # 副本必须在仓库外：放在 repo/runs 里时，副本里的 git 会向上找到
        # 父仓库，status 把副本自己列成未跟踪文件，边界检查直接失效。
        self.root = self.repo.parent / "eel-evolve"
        self.root.mkdir(parents=True, exist_ok=True)

    # ---- 变异 ----
    def begin(self, goal: str) -> Proposal:
        pid = f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
        stage = self.root / f"stage-{pid}" / "eel-replica"
        self._copy_tree(self.repo, stage)
        return Proposal(id=pid, goal=goal, stage=stage,
                        created_at=time.strftime("%Y-%m-%dT%H:%M:%S"))

    def _copy_tree(self, src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*SKIP_DIRS),
                        dirs_exist_ok=True)
        # runs/ 的内容不拷（可能有几个 G 的产物），但**目录必须存在**：
        # 有测试会往 runs/_test 里写东西，缺目录会让它们误判失败——
        # 那是闸门误杀，不是改动有问题（实测过一次）。
        (dst / "runs").mkdir(parents=True, exist_ok=True)

        # 副本独立成仓：否则 status 会向上借用父仓库，边界检查形同虚设
        _git(dst, "init", "-q")
        _git(dst, "add", "-A")
        _git(dst, "-c", "user.name=EEL Evolver",
             "-c", "user.email=evolve@local", "commit", "-qm", "stage base")

    # ---- 边界检查 ----
    def review(self, proposal: Proposal) -> Proposal:
        """列出改动，检查是否越界。越界就整份作废，不挑着改。"""
        output = _git(proposal.stage, "status", "--porcelain")
        changed = [line[3:].strip() for line in output.splitlines() if line.strip()]
        proposal.changed = changed
        for path in changed:
            normalized = path.replace("\\", "/")
            if normalized in FORBIDDEN:
                proposal.allowed = False
                proposal.reason = f"改了禁区文件：{normalized}（这是监管层的宪法）"
                return proposal
            if not any(normalized.startswith(p) for p in ALLOWED_PREFIXES):
                proposal.allowed = False
                proposal.reason = f"超出允许范围：{normalized}"
                return proposal
        if not changed:
            proposal.allowed = False
            proposal.reason = "没有任何改动"
        return proposal

    # ---- 验收 ----
    @staticmethod
    def _test_env() -> dict[str, str]:
        """跑验收时的环境：去掉会被继承的编码覆盖。

        `PYTHONIOENCODING=utf-8` 会让测试里的子进程输出编码和父进程解码
        不一致，某些按本地编码解码的断言就会失败——那是环境噪声，
        不是改动的问题（实测踩过：同副本手工跑全绿，闸门报 8 个失败）。
        """
        env = dict(os.environ)
        for key in ("PYTHONIOENCODING", "PYTHONUTF8", "PYTHONSTARTUP"):
            env.pop(key, None)
        return env

    def validate(self, proposal: Proposal, retries: int = 1) -> Proposal:
        """跑测试。失败会重试一次——实测闸门会抖（同一副本手工跑全绿，
        自动跑报 8 个失败），单次失败就拒会把好改动误杀。

        连续两次失败才判不通过；两次的输出都留在记录里，便于事后判断
        是"真坏了"还是"又抖了"。
        """
        attempts: list[str] = []
        for attempt in range(retries + 1):
            proc = subprocess.run(
                [self.python, "-m", "unittest", "discover",
                 "-s", self.tests_dir, "-t", "."],
                cwd=str(proposal.stage), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
                env=self._test_env())
            output = (proc.stdout or "") + (proc.stderr or "")
            attempts.append(output)
            if proc.returncode == 0:
                proposal.tests_ok = True
                proposal.test_output = output
                proposal.test_attempts = attempt + 1
                return proposal

        proposal.tests_ok = False
        proposal.test_attempts = len(attempts)
        # 留最后一次的输出，前面几次的失败行也带一句，便于区分抖动与真坏
        tails = []
        for i, output in enumerate(attempts, 1):
            fails = [ln for ln in output.splitlines()
                     if ln.startswith(("FAIL:", "ERROR:"))]
            tails.append(f"[第 {i} 次] {len(fails)} 个失败："
                         + "；".join(fails[:3]))
        proposal.test_output = "\n".join(tails) + "\n" + attempts[-1][-2000:]
        return proposal

    # ---- 落地 ----
    def land(self, proposal: Proposal, supervisor_note: str = "") -> Proposal:
        """全绿才落地：把副本里的改动拷回活仓库并提交。"""
        if not proposal.allowed or not proposal.tests_ok:
            self._log(proposal, note="未落地：" +
                      (proposal.reason or "测试未通过"))
            return proposal

        for rel in proposal.changed:
            src = proposal.stage / rel
            dst = self.repo / rel
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            elif dst.exists():
                dst.unlink()          # 副本里删掉的文件，活仓库也删

        message = ("evolve: " + proposal.goal[:60] + "\n\n"
                   f"proposal: {proposal.id}\n"
                   f"tests: green\n"
                   + (f"note: {supervisor_note}\n" if supervisor_note else ""))
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.name=EEL Evolver",
             "-c", "user.email=evolve@local", "commit", "-m", message)
        proposal.commit = _git(self.repo, "rev-parse", "--short", "HEAD").strip()
        proposal.landed = bool(re.match(r"^[0-9a-f]{6,}$", proposal.commit))
        self._log(proposal, note="已落地")
        return proposal

    def rollback(self, commit: str) -> str:
        return _git(self.repo, "revert", "--no-edit", commit)

    # ---- 账本 ----
    def _log(self, proposal: Proposal, note: str) -> None:
        ledger = self.root / "ledger.jsonl"
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({**proposal.to_dict(), "note": note},
                                ensure_ascii=False) + "\n")


def summarise(proposal: Proposal) -> str:
    """给对话用的一句话结论（不贴测试全文）。"""
    if not proposal.allowed:
        return f"没落地：{proposal.reason}"
    if not proposal.tests_ok:
        tail = "；".join(proposal.test_output.strip().splitlines()[-3:])
        return f"改了 {len(proposal.changed)} 个文件，但测试没过，没落地。{tail[:120]}"
    if proposal.landed:
        return (f"改了 {len(proposal.changed)} 个文件，测试全绿，已落地 "
                f"commit {proposal.commit}")
    return "测试通过但没落地（未执行 land）"
