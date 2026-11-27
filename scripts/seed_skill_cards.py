"""生成外部 skill / agent 的技能卡（一次性的数据落盘脚本）。

所有卡片都标注 `evidence` 等级，来源可核查。**没有任何一张标 `executed`，
除了我们自己的 agent**——因为在这个环境里我们没能执行它们。

证据说明：
- `listing`：只看到 anthropics/skills 仓库的目录名（19 个 skill 的清单）
- `docs`：读到仓库的公开描述（api.github.com 的 description 字段）
- `executed`：本仓库自己的 AgentSet，真实跑过
"""

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "skills"

ANTHROPICS = "https://github.com/anthropics/skills/tree/main/skills"

CARDS = [
    {
        "id": "anthropics-docx",
        "name": "docx",
        "source": f"{ANTHROPICS}/docx",
        "evidence": "listing",
        "domain": "doc.word",
        "produces": ["docx"],
        "requires": [],
        "notes": "目录名即能力声明。未见正文（GitHub 正文页在本环境不可达）。",
    },
    {
        "id": "anthropics-xlsx",
        "name": "xlsx",
        "source": f"{ANTHROPICS}/xlsx",
        "evidence": "listing",
        "domain": "doc.sheet",
        "produces": ["xlsx"],
        "requires": [],
        "notes": "同上。",
    },
    {
        "id": "anthropics-pptx",
        "name": "pptx",
        "source": f"{ANTHROPICS}/pptx",
        "evidence": "listing",
        "domain": "doc.deck",
        "produces": ["pptx"],
        "requires": [],
        "notes": "同上。",
    },
    {
        "id": "anthropics-pdf",
        "name": "pdf",
        "source": f"{ANTHROPICS}/pdf",
        "evidence": "listing",
        "domain": "doc.pdf",
        "produces": ["pdf"],
        "requires": [],
        "notes": "同上。",
    },
    {
        "id": "anthropics-webapp-testing",
        "name": "webapp-testing",
        "source": f"{ANTHROPICS}/webapp-testing",
        "evidence": "listing",
        "domain": "web.test",
        "produces": ["test_report"],
        "requires": ["running_webapp"],
        "notes": "保守只记 test_report；截图能力未在目录名中体现，不替它声明。",
    },
    {
        "id": "anthropics-algorithmic-art",
        "name": "algorithmic-art",
        "source": f"{ANTHROPICS}/algorithmic-art",
        "evidence": "listing",
        "domain": "art.generative",
        "produces": ["generative_art"],
        "requires": [],
        "notes": "放在这里是为了演示 N/A：我们的任务集里没有这个域，"
                 "它应当被判为「不适用」，而不是 0 分。",
    },
    {
        "id": "voyager",
        "name": "Voyager",
        "source": "https://github.com/MineDojo/Voyager",
        "evidence": "docs",
        "domain": "embodied",
        "produces": ["executable_skill", "verification"],
        "requires": ["minecraft_runtime"],
        "notes": "仓库描述：An Open-Ended Embodied Agent with LLMs。技能是 JS 函数，靠环境反馈自验证。",
    },
    {
        "id": "awm",
        "name": "AWM",
        "source": "https://github.com/zorazrw/agent-workflow-memory",
        "evidence": "docs",
        "domain": "web.test",
        "produces": ["workflow"],
        "requires": ["web_navigation"],
        "notes": "仓库描述：AWM: Agent Workflow Memory。产出可复用 workflow，不直接产出测试报告。",
    },
    {
        "id": "superpowers",
        "name": "superpowers",
        "source": "https://github.com/obra/superpowers",
        "evidence": "docs",
        "domain": "code.repair",
        "produces": ["methodology_skill"],
        "requires": ["coding_agent"],
        "notes": "仓库描述：agentic skills framework & software development methodology。是方法论脚手架，不承诺产出构建结果。",
    },
    {
        "id": "eel-dep-repair",
        "name": "eel:dep-repair",
        "source": "本仓库 eel-replica（assets/nodes/route.repair-missing-dep）",
        "evidence": "executed",
        "domain": "code.repair",
        "produces": ["build_ok", "tests_pass"],
        "requires": ["repo", "build", "cause"],
        "notes": "我们自己的特化 Agent，经 evalkit 真实执行并评分。作为参照基准，不参与对外排名。",
    },
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for card in CARDS:
        path = OUT / f"{card['id']}.json"
        path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("wrote", path.name)


if __name__ == "__main__":
    main()
