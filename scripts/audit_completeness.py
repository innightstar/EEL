"""完备性审计（修正版）：区分「产品路径」「分析路径」「无人使用」。

上一版只扫了 `eel/` 内部的 import，漏掉脚本对模块的引用，把一堆在用的模块
误判成孤立。判据改成三分类：

| 类别 | 判据 | 含义 |
|---|---|---|
| **产品** | 从入口脚本可达 | 长期迭代真正会跑到 |
| **分析** | 只被 probe_*.py / 报告脚本用到 | 有用，但不在主链上 |
| **无人使用** | 没有任何 .py 引用 | 死重，要么接上要么删 |

不追求"全都接上"——分析脚本本来就是旁路。但要区分"旁路"和"死重"。
"""

import ast
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PRODUCT_ENTRIES = ["scripts/eel_entry.py", "scripts/run_long_task.py",
                   "scripts/run_crew.py"]


def eel_imports(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("eel."):
                out.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("eel."):
                    out.add(alias.name.split(".")[1])
    return out


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    modules = {p.stem for p in (ROOT / "eel").glob("*.py") if p.stem != "__init__"}

    internal = {p.stem: eel_imports(p) for p in (ROOT / "eel").glob("*.py")}
    scripts = {p.stem: eel_imports(p) for p in (ROOT / "scripts").glob("*.py")}
    tests = {p.stem: eel_imports(p) for p in (ROOT / "tests").glob("*.py")}

    # 谁用到谁（含脚本与测试）
    used_by: dict[str, set[str]] = {m: set() for m in modules}
    for name, deps in {**internal, **scripts, **tests}.items():
        for dep in deps:
            if dep in used_by:
                used_by[dep].add(name)

    # 产品可达闭包
    reachable: set[str] = set()
    stack: list[str] = []
    for entry in PRODUCT_ENTRIES:
        name = Path(entry).stem
        deps = scripts.get(name, set())
        for dep in deps:
            if dep in modules and dep not in reachable:
                reachable.add(dep)
                stack.append(dep)
    while stack:
        cur = stack.pop()
        for dep in internal.get(cur, ()):
            if dep in modules and dep not in reachable:
                reachable.add(dep)
                stack.append(dep)

    # probe/分析脚本用到的
    analysis: set[str] = set()
    for name, deps in scripts.items():
        if name.startswith("probe_") or name.startswith("audit_"):
            analysis |= {d for d in deps if d in modules}
    analysis -= reachable

    dead = [m for m in modules
            if m not in reachable and m not in analysis and not used_by[m]]
    test_only = [m for m in modules if m not in reachable and m not in analysis
                 and used_by[m] and all(u in tests for u in used_by[m])]

    print(f"模块 {len(modules)} 个")
    print(f"  产品路径可达   {len(reachable):2d}  {sorted(reachable)}")
    print(f"  仅分析脚本用   {len(analysis):2d}  {sorted(analysis)}")
    print(f"  仅测试用       {len(test_only):2d}  {sorted(test_only)}")
    print(f"  无人使用       {len(dead):2d}  {sorted(dead)}")


if __name__ == "__main__":
    main()
