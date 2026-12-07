"""把仓库里的技能装进 DSH 的技能根（用 junction，保持单一事实源）。

DSH 的发现规则（`dsh-skill-filesystem`）：

    <projectRoot>/.dsh/skills/<name>/SKILL.md      rank 100
    <dshHome>/skills/<name>/SKILL.md              rank 400

`projectRoot` = 最近的含 `.git` 的祖先；没有就是 cwd。
技能只扫根目录**第一层**，嵌套的 `**/SKILL.md` 不会被发现。

为什么用 junction 而不是复制：复制等于两份真相，改一份另一份过期——而且过期是
静默的。junction 让仓库里的文件就是技能本体。

用法：
    python scripts/install_skills.py                # 装到 <workspace>/.dsh/skills
    python scripts/install_skills.py --target ~/.dsh/skills   # 装到用户级（rank 400）
    python scripts/install_skills.py --dry-run      # 只看会做什么
"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"


def project_root(start: Path) -> Path:
    """最近的含 .git 的祖先；没有就返回 start。"""
    cur = start.resolve()
    while True:
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return start.resolve()
        cur = cur.parent


def default_target() -> Path:
    """默认装到 projectRoot/.dsh/skills——DSH 的 rank 100。"""
    return project_root(Path.cwd()) / ".dsh" / "skills"


def link(link_path: Path, target: Path, dry: bool) -> str:
    if link_path.exists() or link_path.is_symlink():
        if link_path.resolve() == target.resolve():
            return "已就绪"
        return f"已存在但不是指向本仓库（{link_path}）——跳过，请手动处理"
    if dry:
        return f"[dry] junction {link_path} → {target}"
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        proc = subprocess.run(["cmd", "/c", "mklink", "/J",
                               str(link_path), str(target)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            return f"失败：{proc.stderr.strip() or proc.stdout.strip()}"
    else:
        link_path.symlink_to(target, target_is_directory=True)
    return "已建立"


def main() -> int:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default=None,
                        help="技能根；默认 <projectRoot>/.dsh/skills")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target_root = Path(args.target).expanduser() if args.target else default_target()
    print(f"技能根：{target_root}")
    if not SKILLS.exists():
        print(f"没有 {SKILLS}")
        return 2

    ok = 0
    def is_skill_dir(path: Path) -> bool:
        return path.is_dir() and not path.name.startswith(("_", "."))

    for skill_dir in sorted(p for p in SKILLS.iterdir() if is_skill_dir(p)):
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            print(f"  跳过 {skill_dir.name}：没有 SKILL.md（DSH 只认这个文件名）")
            continue
        result = link(target_root / skill_dir.name, skill_dir, args.dry_run)
        mark = "✓" if result in ("已建立", "已就绪") or result.startswith("[dry]") else "✗"
        print(f"  {mark} {skill_dir.name:12s} {result}")
        if mark == "✓":
            ok += 1

    print(f"\n完成：{ok} 个技能。DSH 会 watch 这个目录，**不需要重启**。")
    if not args.dry_run:
        print("验证：让 agent 读一次目录，或直接说\"用 eel 看看状态\"。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
