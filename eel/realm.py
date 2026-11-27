"""真域：修一个真的坏掉的 Python 仓库。

之前所有实验都在玩具域上（install / rebuild 是模拟动作）。这里换成真东西：
真的写文件、真的跑 `python check.py`、真的用退出码判定成败。

十类缺陷，覆盖"实现错了"和"测试本身错了"这两种根本不同的问题：

| 缺陷 | 真实报错 | 谁来修 |
|---|---|---|
| `wrong_result` | AssertionError: add 结果不对 | 改实现 |
| `wrong_mul` | AssertionError: mul 结果不对 | 改实现 |
| `missing_file` | ModuleNotFoundError: calc | 改实现（新建文件） |
| `import_error` | ModuleNotFoundError: helper | 改实现（删坏导入） |
| `syntax_error` | SyntaxError: expected ':' | 改实现 |
| `name_typo` | NameError: add_impl | 改实现 |
| `type_error` | TypeError: str + int | 改实现 |
| `circular_import` | ImportError: partially initialized | 改实现 |
| `runtime_error` | ZeroDivisionError | 改实现 |
| **`test_file_bug`** | AssertionError: 测试期望写错了 | **改测试** |

最后一条是关键：**实现是对的，测试写错了。** 一个"只会重写实现"的 agent 在这里
必然失败——所以路线里必须有条件分支（`flow.real-fix-test` 只在 `cause == test_file_bug`
时执行）。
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

# 测试文件自身写错：期望值写成了 6，消息也明说了
CHECK_BUGGY = """\
from calc import add, mul

assert add(2, 3) == 6, "测试期望写错了"
assert mul(2, 3) == 6, "mul 结果不对"
print("OK")
"""

GOOD_CALC = """\
def add(a, b):
    return a + b


def mul(a, b):
    return a * b
"""

BROKEN: dict[str, str | None] = {
    "wrong_result": """\
def add(a, b):
    return a - b


def mul(a, b):
    return a * b
""",
    "wrong_mul": """\
def add(a, b):
    return a + b


def mul(a, b):
    return a + b
""",
    "missing_file": None,  # calc.py 根本不存在
    "import_error": """\
from helper import _unused  # helper 不存在


def add(a, b):
    return a + b


def mul(a, b):
    return a * b
""",
    "syntax_error": """\
def add(a, b)
    return a + b


def mul(a, b):
    return a * b
""",
    "name_typo": """\
def add(a, b):
    return add_impl(a, b)


def mul(a, b):
    return a * b
""",
    "type_error": """\
def add(a, b):
    return a + str(b)  # int + str → TypeError


def mul(a, b):
    return a * b
""",
    "circular_import": """\
from helper import compute  # helper 又反过来 import calc → 循环导入


def add(a, b):
    return a + b


def mul(a, b):
    return a * b
""",
    "runtime_error": """\
def add(a, b):
    return 1 // 0


def mul(a, b):
    return a * b
""",
    "test_file_bug": GOOD_CALC,  # 实现是对的
}

IMPL_CAUSES = tuple(c for c in BROKEN if c != "test_file_bug")

HELPER = """\
from calc import add  # 循环导入的另一半


def compute(a, b):
    return add(a, b)
"""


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
    """从真实报错里判类别。顺序有意义：先判最具体的。"""
    text = output
    low = text.lower()
    # 测试自身写错：它的消息自己说了
    if "测试期望写错了" in text:
        return "test_file_bug"
    if "syntaxerror" in low or "indentationerror" in low:
        return "syntax_error"
    if "zerodivisionerror" in low:
        return "runtime_error"
    if "typeerror" in low and ("str" in low or "unsupported operand" in low):
        return "type_error"
    if "nameerror" in low:
        return "name_typo"
    if "partially initialized" in low or "circular" in low:
        return "circular_import"
    if "modulenotfounderror" in low and "helper" in low:
        return "import_error"
    if "modulenotfounderror" in low or "no module named" in low:
        return "missing_file"
    if "mul 结果不对" in text:
        return "wrong_mul"
    if "assert" in low or "add 结果不对" in text:
        return "wrong_result"
    return "unknown"


def make_repo(root: Path, defect: str) -> Path:
    """铺一个真的坏仓库。先清干净——包括 `__pycache__`。"""
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / "check.py").write_text(
        CHECK_BUGGY if defect == "test_file_bug" else CHECK, encoding="utf-8"
    )
    content = BROKEN.get(defect)
    if content is not None:
        (root / "calc.py").write_text(content, encoding="utf-8")
    if defect == "circular_import":
        (root / "helper.py").write_text(HELPER, encoding="utf-8")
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
        if cause not in IMPL_CAUSES and cause != "test_file_bug":
            return StepOutcome(ok=False, note=f"无法修复的病因：{cause}")
        if cause == "test_file_bug":
            # 这里必须**拒绝**：实现本身没错，改实现只会掩盖问题。
            return StepOutcome(ok=False, note="实现本身没问题，不该改实现")
        (repo / "calc.py").write_text(GOOD_CALC, encoding="utf-8")
        state["build"] = "fixed"
        return StepOutcome(ok=True, note=f"已按 {cause} 修复实现")

    def fix_test(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        repo = Path(state["repo"])
        if state.get("cause") != "test_file_bug":
            return StepOutcome(ok=False, note="不是测试自身的问题，不该改测试")
        (repo / "check.py").write_text(CHECK, encoding="utf-8")
        state["test_fixed"] = True
        return StepOutcome(ok=True, note="已修正测试里的错误期望")

    def verify(state: dict[str, Any], args: dict[str, Any]) -> StepOutcome:
        repo = Path(state["repo"])
        if state.get("build") != "fixed" and not state.get("test_fixed"):
            return StepOutcome(ok=False, note="尚未修复，不能验证")
        ok, out = _run_check(repo)
        state["tests"] = "pass" if ok else "fail"
        return StepOutcome(ok=ok, note="check 通过" if ok else out[:80])

    box.register("diagnose", diagnose)
    box.register("patch", patch)
    box.register("fix_test", fix_test)
    box.register("verify", verify)
    return box


def real_assets() -> AssetSet:
    """三条流 + 一个条件分支 + 一条路线。"""
    assets: dict[str, Asset] = {}

    assets["flow.real-diagnose"] = Asset(
        id="flow.real-diagnose", kind=AssetKind.FLOW,
        why=Rationale(claim="先跑一次 check.py 才知道坏在哪", evidence=["repo:sandbox"]),
        action=Action("diagnose"), reads=["repo"], writes=["cause", "diagnosed"],
        expects={"diagnosed": True},
        notes="真 subprocess：退出码与 stderr 都是真的。",
    )
    assets["flow.real-fix-test"] = Asset(
        id="flow.real-fix-test", kind=AssetKind.FLOW,
        why=Rationale(
            claim="当实现正确而测试写错时，改测试是唯一正确动作",
            evidence=["repo:sandbox", "case:test_file_bug"],
        ),
        action=Action("fix_test"), reads=["repo", "cause"], writes=["test_fixed"],
        entry=Precondition(all_of=["cause == test_file_bug"]),
        expects={"test_fixed": True},
        notes="入口条件让它只在测试自身有错时执行；其余情况跳过并记 trace。",
    )
    assets["flow.real-patch"] = Asset(
        id="flow.real-patch", kind=AssetKind.FLOW,
        why=Rationale(claim="已知病因时重写实现是唯一有效动作", evidence=["repo:sandbox"]),
        action=Action("patch"), reads=["repo", "cause"], writes=["build"],
        entry=Precondition(any_of=[f"cause == {c}" for c in IMPL_CAUSES]),
        expects={"build": "fixed"},
        notes="测试自身写错时会被入口条件跳过——那时改实现是错的。",
    )
    assets["flow.real-verify"] = Asset(
        id="flow.real-verify", kind=AssetKind.FLOW,
        why=Rationale(claim="只有真跑过 check.py 才算修好", evidence=["repo:sandbox"]),
        action=Action("verify"), reads=["repo", "build", "test_fixed"], writes=["tests"],
        expects={"tests": "pass"},
    )
    assets["route.real-fix"] = Asset(
        id="route.real-fix", kind=AssetKind.ROUTE,
        why=Rationale(
            claim="诊断→(改测试|改实现)→验证 是修构建的最短可行路线",
            evidence=["repo:sandbox"],
        ),
        entry=Precondition(all_of=["phase == fix"]),
        children=[
            "flow.real-diagnose",
            "flow.real-fix-test",
            "flow.real-patch",
            "flow.real-verify",
        ],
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
    """真域的自由探索策略：诊断 →（改测试|改实现）→ 验证。"""

    def __init__(self, waste_prob: float = 0.0) -> None:
        self.waste_prob = waste_prob

    def next_tool(self, state: dict[str, Any], rng) -> str:
        if self.waste_prob > 0 and rng.random() < self.waste_prob:
            return "diagnose"
        if not state.get("diagnosed"):
            return "diagnose"
        if state.get("cause") == "test_file_bug":
            return "fix_test" if not state.get("test_fixed") else "verify"
        if state.get("build") != "fixed":
            return "patch"
        return "verify"
