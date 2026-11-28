"""从真实语料里收集任务：按能力族聚合成可执行的大任务。

原则：**只把能绑上工具的技能算作可执行任务**，其余照实记录为"不可执行"——
把不可执行的也塞进"通过率"里，就是在用样本量掩盖缺口。

能力族（当前平台已有的工具绑定）：

| 族 | 判定线索（来自技能自己的描述） | 验收 |
|---|---|---|
| `report` | 报表 / 汇总 / 透视表 / 明细 | 两页 + 区域汇总 |
| `chart` | 图表 / 可视化 / 出图 | 两页 + 图表对象 + 区域汇总 |
| `pro` | 多表 / join / 毛利 / 异常 | 四页 + join 列 + 品类毛利 + 异常 + 加粗 |
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CORPUS = ROOT / "data" / "skillhub" / "random.jsonl"
OUT = ROOT / "specs" / "tasks" / "collected.json"

FAMILIES = {
    "pro": ("多表", "join", "毛利", "异常"),
    "chart": ("图表", "可视化", "出图"),
    "report": ("报表", "汇总", "透视表", "明细"),
}

# 这些分类才可能是文档/表格处理
CATEGORIES = {"office-efficiency", "data-analysis", "professional"}

# 领域门槛：技能名/描述里必须真的在处理数据。没有这道门，关键词匹配会把
# 「学术论文写作」（提到"图表"）、「解剖学教材」（提到"异常"）也绑进来。
DOMAIN_CUES = ("数据", "表格", "Excel", "excel", "报表", "财务", "统计",
               "汇总", "账", "csv", "xlsx")

# 能力门槛：族线索必须出现在"做某事"的语境里，而不是随便提到
ACTION_CUES = ("生成", "导出", "处理", "转换", "汇总", "制作", "整理", "输出")


def family_of(text: str) -> str | None:
    for family, cues in FAMILIES.items():      # pro 优先：它要求最具体
        if any(cue in text for cue in cues):
            return family
    return None


def passes_gates(name: str, desc: str) -> tuple[bool, str]:
    text = name + desc
    if not any(cue in text for cue in DOMAIN_CUES):
        return False, "不是数据处理类"
    if not any(cue in text for cue in ACTION_CUES):
        return False, "没说明要做什么动作"
    return True, ""


def main() -> None:
    if not CORPUS.exists():
        print(f"缺少语料：{CORPUS}")
        return
    rows = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines()
            if line.strip()]

    picked: list[dict] = []
    rejected: list[dict] = []
    seen_family: dict[str, int] = {}
    for row in rows:
        if row.get("category") not in CATEGORIES:
            continue
        if row.get("requires_api_key"):
            continue                            # 要凭据的做不到可复现执行
        name = row.get("name") or ""
        desc = row.get("description_zh") or ""
        text = name + desc
        family = family_of(text)
        if family is None:
            continue
        ok, why = passes_gates(name, desc)
        if not ok:
            rejected.append({"skill": row["slug"], "name": name, "why": why})
            continue
        if seen_family.get(family, 0) >= 3:
            continue
        seen_family[family] = seen_family.get(family, 0) + 1
        picked.append({
            "skill": row["slug"],
            "name": name,
            "source": row.get("homepage", ""),
            "declared": desc[:300],
            "downloads": row.get("downloads", 0),
            "family": family,
            "runnable": True,
            "evidence": "docs（语料里的 description_zh）",
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"tasks": picked, "rejected": rejected},
                              ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")

    print(f"语料 {len(rows)} 条 → 收集 {len(picked)} 个可执行任务"
          f"（被领域/动作门槛拒掉 {len(rejected)} 个）")
    for t in picked:
        print(f"  [{t['family']:6s}] {t['name'][:28]:30s} {t['skill'][:40]}")
    if rejected:
        print("  被拒样例：")
        for r in rejected[:3]:
            print(f"    - {r['name'][:24]:26s} {r['why']}")
    print(f"→ {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
