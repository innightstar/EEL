"""核对运行期依赖：跑完整测试，记录实际被导入的第三方顶层模块。

比静态扫 import 更可靠——它抓的是**真跑一遍**之后的模块图。
"""

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BEFORE = set(sys.modules)


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    print(f"tests run={result.testsRun} failures={len(result.failures)} "
          f"errors={len(result.errors)}")

    stdlib = set(sys.stdlib_module_names)
    local = {"eel", "skills", "checks", "assertlang", "tests", "scripts"}
    third = {}
    for name in set(sys.modules) - BEFORE:
        top = name.split(".")[0]
        if top in stdlib or top in local or top.startswith("_"):
            continue
        third.setdefault(top, sys.modules[name])

    print("\n运行期第三方顶层模块：")
    for top in sorted(third):
        mod = third[top]
        version = getattr(mod, "__version__", "?")
        print(f"  {top:14s} {version}")

    print("\n拿这些去对 requirements.txt：", ", ".join(sorted(third)))


if __name__ == "__main__":
    main()
