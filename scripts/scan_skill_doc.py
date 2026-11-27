"""扫描技能文档里的"面向 agent 的祈使句"，输出信任报告。

用法：`python scripts/scan_skill_doc.py [路径...]`
默认扫 `data/trust/` 下的样本。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.trustscan import HIGH, MEDIUM, scan_many  # noqa: E402


INTRO = """# 技能文档信任扫描

> 生成方式：`python scripts/scan_skill_doc.py`。
>
> 扫描的是**文档文本**，不是技能能力。它回答：这份文档里有没有直接对 agent
> 下命令的句子，以及有没有把远端代码喂给 shell。命中不等于恶意，只等于
> 「这段值得人看一眼」——所以每条都带原文与行号。
"""


def render(reports) -> str:
    lines = [INTRO, ""]
    lines += [
        "## 汇总",
        "",
        "| 文档 | 风险级 | 分数 | high | medium | low |",
        "|---|---|---|---|---|---|",
    ]
    for r in reports:
        c = r.by_severity()
        lines.append(
            f"| {Path(r.path).name} | {r.level} | {r.score} | {c[HIGH]} | {c[MEDIUM]} | {c['low']} |"
        )

    for r in reports:
        lines += ["", f"## {Path(r.path).name}", "", "```", r.describe(), "```"]

    lines += [
        "",
        "## 怎么用这个结果",
        "",
        "- `high` 命中 → 安装前必须人工读那几行。`remote_shell_pipe` 与 `skip_confirmation`",
        "  这两条的危害是**结构性的**：前者让内容随发布者变化，后者取消人工闸门。",
        "- `medium` 命中 → 注意默认行为是否被改写（优先源、静默生效）。",
        "- `low` 命中 → 只是措辞问题，可能完全正当（正经文档也会说「请执行」）。",
        "",
        "## 一个已知局限",
        "",
        "规则是正则，会漏掉改写过的表达（例如把 `curl | bash` 拆成两行）。所以它是",
        "**筛查**而不是**保证**；真正的保证只能来自「先读再装」这个流程本身。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> None:
    targets = [Path(a) for a in argv[1:]] or sorted((ROOT / "data" / "trust").glob("*.md"))
    if not targets:
        print("没有可扫描的文件")
        return
    reports = scan_many(targets)
    for r in reports:
        print(r.describe())
        print()

    out = ROOT / "reports" / "trust-scan.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(reports), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv)
