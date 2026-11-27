"""真域：修一个真的坏掉的 Python 仓库。

之前所有实验都在玩具域上（install / rebuild 是模拟动作）。这里换成真东西：
真的写文件、真的跑 `python check.py`、真的用退出码判定成败。

三个缺陷类别，对应三种修法：

| 缺陷 | 现象 | 修法 |
|---|---|---|
| `wrong_result` | 断言失败（返回值不对） | 重写实现 |
| `missing_file` | ModuleNotFoundError | 创建缺失模块 |
| `import_error` | 导入不存在的名字 | 修正导入 |

三个工具（`diagnose` / `patch` / `verify`）就是三条流。状态句柄沿用
`cause` / `build` / `tests`，这样现有资产 schema、Q 校验、面积统计全部不用改。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model import Action, Asset, AssetKind, AssetSet, Precondition, Rationale
from .tools import StepOutcome, Toolbox


CHECK = """\
from calc import add, mul

assert add(2, 3) == 5, "add 结果不对"
assert mul(2, 3) == 6, "mul 结果不对"
print("OK")
"""

GOOD_CALC = """\
def add(a, b):
    return a + b


def mul(a, b):
    return a * b
"""

BROKEN = {
    "wrong_result": """\
def add(a, b):
    return a - b


def mul(a, b):
    return a * b
""",
    "missing_file": None,  # 整个 calc.py 不存在
    "import_error": """\
from helper import _unused  # helper 不存在


def add(a, b):
    return a + b


def mul(a, b):
    return a * b
""",
}


def _run_check(repo: Path) -> tuple[bool, str]:
    """真的跑一次，看退出码。

    `-B` 不是可选项：不加它，第一次诊断会把坏版本的 `.pyc` 写进 `__pycache__`，
    修复后 Python 仍可能读到旧字节码，于是 `add(2,3)` 依然返回 -1，
    验证永远失败。真域里这类**副作用缓存**最容易被当成"修复没生效"。
    """
    proc = subprocess.run(
        [sys.executable, "-B", "check.py"],
        cwd=str(repo), capture_output=True, text=True, timeout=60,
    )
    return proc.returncode == 0, (proc.stderr or proc.stdout or "").strip()


def classify(output: str) -> str:
    """从真实报错里判类别——这是 diagnose 流的实际工作。"""
    text = output.lower()
    if "modulenotfounderror" in text and "helper" in text:
        return "import_error"
    if "modulenotfounderror" in text or "no module named" in text:
        return "missing_file"
    if "assert" in text or "结果不对" in output:
        return "wrong_result"
    return "unknown"


def make_repo(root: Path, defect: str) -> Path:
    """铺一个真的坏仓库。先清干净——包括 `__pycache__`。"""
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / "check.py").write_text(CHECK, encoding="utf-8")
    content = BROKEN.get(defect)
    if content is not None:
        (root / "calc.py").write_text(content, encoding="utf-8")
    return root


def real_toolbox() -> Toolbox:
    box = Toolbox()

    def diagnose(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        repo = Path(state["repo"])
        ok, out = _run_check(repo)
        cause = "none" if ok else classify(out)
        state["cause"] = cause
        state["diagnosed"] = True
        return StepOutcome(ok=cause not in ("unknown",), note=cause)

    def patch(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        repo = Path(state["repo"])
        cause = state.get("cause")
        if cause not in BROKEN:
            return StepOutcome(ok=False, note=f"无法修复的病因：{cause}")
        (repo / "calc.py").write_text(GOOD_CALC, encoding="utf-8")
        state["build"] = "fixed"
        return StepOutcome(ok=True, note=f"已按 {cause} 修复")

    def verify(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        repo = Path(state["repo"])
        if state.get("build") != "fixed":
            return StepOutcome(ok=False, note="尚未修复，不能验证")
        ok, out = _run_check(repo)
        state["tests"] = "pass" if ok else "fail"
        return StepOutcome(ok=ok, note="check 通过" if ok else out[:80])

    box.register("diagnose", diagnose)
    box.register("patch", patch)
    box.register("verify", verify)
    return box


def real_assets() -> AssetSet:
    """三条流 + 一条路线。schema 与玩具域完全一致。"""
    assets: dict[str, Asset] = {}

    assets["flow.real-diagnose"] = Asset(
        id="flow.real-diagnose", kind=AssetKind.FLOW,
        why=Rationale(claim="先跑一次 check.py 才知道坏在哪", evidence=["repo:sandbox"]),
        action=Action("diagnose"), reads=["repo"], writes=["cause", "diagnosed"],
        expects={"diagnosed": True},
        notes="真 subprocess：退出码与 stderr 都是真的。",
    )
    assets["flow.real-patch"] = Asset(
        id="flow.real-patch", kind=AssetKind.FLOW,
        why=Rationale(claim="已知病因时重写实现是唯一有效动作", evidence=["repo:sandbox"]),
        action=Action("patch"), reads=["repo", "cause"], writes=["build"],
        expects={"build": "fixed"},
    )
    assets["flow.real-verify"] = Asset(
        id="flow.real-verify", kind=AssetKind.FLOW,
        why=Rationale(claim="只有真跑过 check.py 才算修好", evidence=["repo:sandbox"]),
        action=Action("verify"), reads=["repo", "build"], writes=["tests"],
        expects={"tests": "pass"},
    )
    assets["route.real-fix"] = Asset(
        id="route.real-fix", kind=AssetKind.ROUTE,
        why=Rationale(claim="诊断→修复→验证 是修构建的最短可行路线", evidence=["repo:sandbox"]),
        entry=Precondition(all_of=["phase == fix"]),
        children=["flow.real-diagnose", "flow.real-patch", "flow.real-verify"],
        expects={"tests": "pass"},
    )
    roots = [a.id for a in assets.values() if a.kind is AssetKind.ROUTE]
    return AssetSet(assets=assets, roots=roots)


@dataclass
class RealTask:
    id: str
    defect: str
    root: Path

    def to_dict(self) -> dict[str, Any]:
        self.root = make_repo(self.root, self.defect)
        return {
            "id": self.id,
            "task_class": "python-repo-fix",
            "state": {"phase": "fix", "repo": str(self.root)},
        }


class RealAgent:
    """真域的自由探索策略：诊断 → 修复 → 验证。

    和玩具域的 ExploreAgent 形状一样，但它调用的是真工具（真 subprocess）。
    `waste_prob` 保留，用来制造真实的噪声地板。
    """

    def __init__(self, waste_prob: float = 0.0) -> None:
        self.waste_prob = waste_prob

    def next_tool(self, state: dict[str, Any], rng) -> str:
        if self.waste_prob > 0 and rng.random() < self.waste_prob:
            return "diagnose"
        if not state.get("diagnosed"):
            return "diagnose"
        if state.get("build") != "fixed":
            return "patch"
        return "verify"

