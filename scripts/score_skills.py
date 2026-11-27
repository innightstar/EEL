"""对 data/skills 里的外部 skill / agent 出一份**声明覆盖度**矩阵。

产出 `reports/skill-matrix.md`，给人看。它回答的问题只有一个：

> 这些 skill 声明的能力，覆盖了我们任务要求的产物吗？

不回答「它们做得好不好」——那需要真实执行，本环境做不到（见报告开头的证据说明）。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.skillcard import (  # noqa: E402
    CoverageTask,
    coverage,
    evidence_caveat,
    load_cards,
    matrix_text,
)


# 任务按下发域划分。每个域内的任务要求**具体产物**，而不是「做得好」。
TASKS = [
    CoverageTask("doc.word.produce", "doc.word", ["docx"]),
    CoverageTask("doc.word.produce+style", "doc.word", ["docx", "style"]),
    CoverageTask("doc.sheet.produce", "doc.sheet", ["xlsx"]),
    CoverageTask("doc.deck.produce", "doc.deck", ["pptx"]),
    CoverageTask("doc.pdf.produce", "doc.pdf", ["pdf"]),
    CoverageTask("web.test.report", "web.test", ["test_report"]),
    CoverageTask("web.test.report+shot", "web.test", ["test_report", "screenshot"]),
    CoverageTask("code.repair.build", "code.repair", ["build_ok"]),
    CoverageTask("code.repair.build+tests", "code.repair", ["build_ok", "tests_pass"]),
    CoverageTask("embodied.skill", "embodied", ["executable_skill"]),
    CoverageTask("embodied.skill+verify", "embodied", ["executable_skill", "verification"]),
]

EVIDENCE_CN = {"executed": "执行", "docs": "文档", "listing": "目录名"}

EVIDENCE_SRC = {
    "executed": "我们真实跑过",
    "docs": "仓库公开描述（api.github.com description）",
    "listing": "仓库目录名",
}

EVIDENCE_STRENGTH = {
    "executed": "能力",
    "docs": "声明",
    "listing": "存在性与命名意图",
}


def render(cards, rows) -> str:
    lines = [
        "# 外部 skill / agent：声明覆盖度矩阵",
        "",
        "> 生成方式：`python scripts/score_skills.py`。",
        "> **本报告不含任何对外部 skill 的执行结果。**",
        "",
        "## 先读这三条，否则会误读下面的数",
        "",
        "1. **这不是排行榜。** `N/A` 表示「该卡不声明适用此域」，不是 0 分。"
        "把 N/A 当 0 分，会得出「Voyager 很差」这种荒谬结论——它只是不在这个域。",
        "2. **证据等级决定结论强度。** 目录名只能谈「存在性与命名意图」，"
        "文档只能谈「声明」，只有执行结果才能谈「能力」。",
        f"3. {evidence_caveat(cards)}",
        "",
        "## 证据分级",
        "",
        "| 等级 | 来源 | 能支撑的结论 | 本批数量 |",
        "|---|---|---|---|",
    ]
    for level in ("executed", "docs", "listing"):
        n = sum(1 for c in cards if c.evidence == level)
        lines.append(
            f"| {level}（{EVIDENCE_CN[level]}） | {EVIDENCE_SRC[level]} | "
            f"{EVIDENCE_STRENGTH[level]} | {n} |"
        )

    lines += ["", "## 矩阵", "", "```", matrix_text(rows), "```", ""]

    lines += [
        "## 逐卡明细",
        "",
        "| skill | 适用域 | 覆盖 | 缺 | 证据 | 来源 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        card = row.card
        score = "N/A" if row.score is None else f"{len(row.covered)}/{row.in_domain}"
        missed = ", ".join(row.missed) or "—"
        src = (f"[{card.source}]({card.source})"
               if card.source.startswith("http") else card.source)
        lines.append(
            f"| {card.name} | {card.domain} | {score} | {missed} | "
            f"{card.evidence} | {src} |"
        )

    lines += [
        "",
        "## 我们的 agent 作为参照",
        "",
        "`eel:dep-repair` 是唯一一张 `executed` 卡：它在 `code.repair` 域上覆盖 "
        "`build_ok` 与 `tests_pass`，且经 `evalkit` 真实执行后评分（见 demo 第 16 节）。",
        "放进这张表**不是为排名**，而是给出「同一把尺、不同证据等级」的样子。",
        "",
        "## 已知缺口",
        "",
        "- **没有执行**：外部 skill 的真实行为未验证，因此不能比较「做得好不好」。",
        "- **正文未读**：`anthropics/skills` 的 SKILL.md 在本环境不可达（GitHub 正文页被阻断），"
        "`produces` 只能从目录名保守推断；`webapp-testing` 的截图能力因此没记。",
        "- **任务集是我们定义的**：它反映「我们关心什么产物」，不代表这些 skill 的真实使用场景。",
        "",
        "## 要提高证据等级，下一步需要",
        "",
        "1. 在本机能跑的环境里用 `evalkit.CommandSubject` 接真实 CLI，证据升到 `executed`；",
        "2. 逐份读 SKILL.md，把 `produces` 从目录名推断改成文档依据（升到 `docs`）；",
        "3. 补一个「同域多实现」的对照（例如两个 docx skill），矩阵才有区分力。",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    cards = load_cards(ROOT / "data" / "skills")
    rows = coverage(cards, TASKS)
    print(matrix_text(rows))
    print()
    print(evidence_caveat(cards))

    out = ROOT / "reports" / "skill-matrix.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(cards, rows), encoding="utf-8")
    print(f"\n-> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
