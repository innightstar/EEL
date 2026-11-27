"""对采集到的 SkillHub 语料做统计，产出 reports/skillhub-corpus.md。

只用稳定字段（`score` 已在采集阶段被丢弃，见 docs/skillhub-api.md）。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.skillhub import SkillRecord, corpus_stats, load_jsonl, rank_by  # noqa: E402

GROUPS = [
    ("all", "全站顺序样本"),
    ("random", "全站随机翻页抽样"),
    ("excel", "关键词 excel"),
    ("word", "关键词 word"),
    ("pdf", "关键词 pdf"),
    ("ppt", "关键词 ppt"),
    ("test", "关键词 test"),
]


def pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "—"


def render(groups: list[tuple[str, str, list[SkillRecord], int]]) -> str:
    lines = [
        "# SkillHub 语料统计",
        "",
        "> 生成方式：`python scripts/report_skillhub.py`（数据由 `scripts/fetch_skillhub.py` 采集）。",
        "> 全站总量 243285（采集时点），样本见下表。**只用稳定字段；`score` 已在采集阶段丢弃。**",
        "",
        "## 一、样本与自包含率",
        "",
        "| 组 | 全站命中 | 采集 | 自包含 | 需 API key | 机构发布者认证 |",
        "|---|---|---|---|---|---|",
    ]
    for name, desc, rows, total in groups:
        st = corpus_stats(rows, total)
        lines.append(
            f"| {desc} | {total} | {st.n} | {st.self_contained} ({pct(st.self_contained, st.n)}) "
            f"| {st.requires_key} | {st.publisher_verified} |"
        )

    lines += ["", "## 二、全站样本的类目与来源", ""]
    all_rows = next(r for n, _, r, _ in groups if n == "all")
    st = corpus_stats(all_rows)
    lines += [
        "| 维度 | 分布 |",
        "|---|---|",
        "| 来源 | " + " / ".join(f"{k} {v}" for k, v in sorted(st.sources.items(), key=lambda kv: -kv[1])) + " |",
        "| 类目 | " + " / ".join(f"{k} {v}" for k, v in sorted(st.categories.items(), key=lambda kv: -kv[1])[:6]) + " |",
        f"| 下载量 | p50 {st.downloads_p50} · p90 {st.downloads_p90} · max {st.downloads_max} |",
        "",
        "**三个值得注意的结论：**",
        "",
        f"1. **企业向主导**：`enterprise` 占 {pct(st.sources.get('enterprise', 0), st.n)}，"
        f"`business-ops` 类目占 {pct(st.categories.get('business-ops', 0), st.n)}。"
        "这个市场的主体不是「开发者工具」，是「招投标 / 商机雷达」这类业务技能。",
        f"2. **多数不自包含**：{pct(st.requires_key, st.n)} 的技能需要外部 API key，"
        "意味着评价它们之前得先有凭据——可评样本被大幅压缩。",
        f"3. **下载长尾极陡**：p50 只有 {st.downloads_p50}，max 到 {st.downloads_max}，"
        "相差三个数量级。用下载量做质量代理会严重失真。",
        "",
        "## 三、各关键词组的热门技能（按下载量 top 5）",
        "",
    ]
    for name, desc, rows, total in groups:
        if name == "all":
            continue
        lines += [f"### {desc}（全站命中 {total}，采集 {len(rows)}）", "",
                  "| 技能 | 类目 | 下载 | 自包含 |", "|---|---|---|---|"]
        for rec in rank_by(rows, "downloads")[:5]:
            lines.append(
                f"| {rec.name} | {rec.category} | {rec.downloads} | "
                f"{'是' if rec.self_contained else '否'} |"
            )
        lines.append("")

    lines += [
        "## 四、这批数据能支撑什么、不能支撑什么",
        "",
        "**能**：全站层面的分布结论（来源、类目、自包含率、下载长尾）、候选清单、"
        "按类目筛选待评价对象。",
        "",
        "**不能**：技能能力评分。API 不提供产物契约（没有 `produces`），"
        "所以「能不能产出要求的产物」仍需读 SKILL.md 人工标注（见 `eel/skillcard.py`）。",
        "",
        "## 五、采集时的两个观察",
        "",
        "- **翻页有重叠**：6 页 × 100 条，累计唯一 594 条（丢 6 条重复）。翻页边界不稳定，"
        "做全量采集时需要以 `slug` 去重。",
        "- **`total` 会变**：一小时前 243271，采集时 243285。任何「全站统计」都要带采集时点。",
        "",
    ]

    # 本次最重要的发现：抽样方式本身就决定结论
    seq = next((r for n, _, r, _ in groups if n == "all"), [])
    rnd = next((r for n, _, r, _ in groups if n == "random"), [])
    if seq and rnd:
        s1, s2 = corpus_stats(seq), corpus_stats(rnd)
        lines += [
            "## 六、最重要的发现：抽样方式本身就是结论的一部分",
            "",
            "同一个平台，两种采样，两个世界：",
            "",
            "| 指标 | 顺序翻页（默认排序前 594 条） | 随机翻页（20 页 / 1995 条） |",
            "|---|---|---|",
            f"| 自包含率 | {pct(s1.self_contained, s1.n)} | **{pct(s2.self_contained, s2.n)}** |",
            f"| `enterprise` 占比 | {pct(s1.sources.get('enterprise', 0), s1.n)} "
            f"| {pct(s2.sources.get('enterprise', 0), s2.n)} |",
            f"| `business-ops` 占比 | {pct(s1.categories.get('business-ops', 0), s1.n)} "
            f"| {pct(s2.categories.get('business-ops', 0), s2.n)} |",
            f"| 下载量 p50 | {s1.downloads_p50} | **{s2.downloads_p50}** |",
            f"| 下载量 max | {s1.downloads_max} | {s2.downloads_max} |",
            "",
            "**默认排序不是随机分布。** 它把高下载、企业向、需 API key 的技能推到前列：",
            "顺序采样会把自包含率从 76% 低估到 20%，把下载中位数高估 **18 倍**。",
            "",
            "这条对评价体系的含义很直接：**任何「这个市场是什么样」的结论，"
            "必须同时说明抽样方式**——否则就是错的。而且这不止是市场的问题："
            "把「默认排序的前 N 条」当成「全部」来排名，是评价系统最常见、也最难自查的偏差。",
            "",
            "顺带一个推论：随机样本里下载量最大值只有 "
            f"{s2.downloads_max}，而顺序样本里出现 {s1.downloads_max} 级别的技能——"
            "说明**目录顶部有强推广位**，头部不等于随机质量。",
            "",
        ]

    return "\n".join(lines)


def total_from_log(name: str) -> int:
    """从采集日志里读「全站命中数」。取最后一次出现，因为翻页时它可能变。"""
    import re

    log = ROOT / "logs" / f"fetch-{name}.log"
    if not log.exists():
        return 0
    hits = re.findall(r"全站\s*(\d+)", log.read_text(encoding="utf-8", errors="replace"))
    return int(hits[-1]) if hits else 0


def main() -> None:
    groups = []
    for name, desc in GROUPS:
        path = ROOT / "data" / "skillhub" / f"{name}.jsonl"
        if not path.exists():
            print(f"跳过（无数据）：{path.name}")
            continue
        rows = load_jsonl(path)
        groups.append((name, desc, rows, total_from_log(name) or len(rows)))

    text = render(groups)
    out = ROOT / "reports" / "skillhub-corpus.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    print(f"组数={len(groups)} 总记录={sum(len(r) for _, _, r, _ in groups)}")


if __name__ == "__main__":
    main()
