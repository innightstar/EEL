"""自检：技能的 frontmatter 是否满足 DSH 的发现要求。

DSH 只认 `<root>/<name>/SKILL.md`，且必须能解析出 `name` 与 `description`；
布尔字段拼错会**整条丢弃并告警**——所以这里也检查可选字段的拼写。
"""

import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"

REQUIRED = ("name", "description")
OPTIONAL = ("whenToUse", "metadata", "disable-model-invocation", "user-invocable")
BOOL_KEYS = ("disable-model-invocation", "user-invocable")
TRUE_WORDS = {"true", "yes", "on", "1"}
FALSE_WORDS = {"false", "no", "off", "0"}


def frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        raise ValueError("文件不以 --- 开头")
    parts = text.split("---")
    if len(parts) < 3:
        raise ValueError("frontmatter 没有闭合的 ---")
    out: dict[str, str] = {}
    for line in parts[1].splitlines():
        if not line.strip() or line.startswith(" "):
            continue
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


def main() -> int:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    problems: list[str] = []
    count = 0
    def is_skill_dir(path: Path) -> bool:
        """`__pycache__`、`_*` 是构建产物，不是技能，别报成问题。"""
        return path.is_dir() and not path.name.startswith(("_", "."))

    for skill_dir in sorted(p for p in SKILLS.iterdir() if is_skill_dir(p)):
        md = skill_dir / "SKILL.md"
        if not md.exists():
            problems.append(f"{skill_dir.name}: 没有 SKILL.md（DSH 不认）")
            continue
        count += 1
        try:
            fm = frontmatter(md.read_text(encoding="utf-8"))
        except ValueError as exc:
            problems.append(f"{skill_dir.name}: {exc}")
            continue

        for key in REQUIRED:
            if not fm.get(key):
                problems.append(f"{skill_dir.name}: 缺必填字段 {key}")
        if fm.get("name") and fm["name"] != skill_dir.name:
            problems.append(
                f"{skill_dir.name}: name={fm['name']!r} 与目录名不一致"
                f"（不一致时调用方会按目录名找，容易错）")
        for key in fm:
            if key not in REQUIRED and key not in OPTIONAL:
                problems.append(f"{skill_dir.name}: 未知字段 {key}")
        for key in BOOL_KEYS:
            if key in fm:
                value = fm[key].lower()
                if value not in TRUE_WORDS | FALSE_WORDS:
                    problems.append(
                        f"{skill_dir.name}: {key}={fm[key]!r} 不是合法布尔"
                        f"（会被整条丢弃）")
        print(f"  {skill_dir.name:12s} {fm.get('name', '?'):12s} "
              f"desc {len(fm.get('description', ''))} 字")

    print(f"\n{count} 个技能")
    if problems:
        print("问题：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("frontmatter 全部合法")
    return 0


if __name__ == "__main__":
    sys.exit(main())
