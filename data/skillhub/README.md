# SkillHub 语料快照

**采集时间**：2026-11-28（全站 `total = 243285`，一小时后复查已变，目录是活的）

**采集方式**：`scripts/fetch_skillhub.py`，只读 `GET https://api.skillhub.cn/api/skills`，
不执行、不安装任何技能。

| 文件 | 采集方式 | 记录数 |
|---|---|---|
| `all.jsonl` | 顺序翻页，6 页 × 100 | 594 |
| `random.jsonl` | **随机翻页 20 页（seed=7）× 100** | 1995 |
| `excel.jsonl` 等 | 关键词过滤，6 页 × 100 | 575 ~ 591 |

## 两个必须记住的口径

1. **`score` 字段不在这些文件里。** 它是批次内相对值（同一个 skill 在
   `pageSize=1/2/3/5` 下分别拿到 100000 / 100000 / 2034 / 2034），跨响应不可比。
   采集时就丢弃了，见 [docs/skillhub-api.md](../../docs/skillhub-api.md)。
2. **顺序样本 ≠ 全站样本。** `all.jsonl` 只代表默认排序的前 594 条：
   自包含率 20%、`business-ops` 占 58%、下载中位数 10853。
   而 `random.jsonl` 给出的是：自包含率 **76%**、`business-ops` 13%、中位数 **608**。
   两个数字都对，但只有在写明抽样方式时才对。

## 已知采集缺陷

- 翻页边界有重叠（6 页 600 条 → 唯一 594 条），已按 `slug` 去重。
- 未做全量采集。想全量需要约 2433 页，脚本支持，但没必要——随机 2000 条已足够做分布估计。
- `keyword` 是唯一生效的搜索参数；`q` / `search` / `kw` / `query` / `name` / `term`
  实测全部被忽略（见 `scripts/probe_search.py`）。
