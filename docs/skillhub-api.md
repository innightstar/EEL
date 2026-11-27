# SkillHub API 探测报告

> 探测时间：2026-11-28。全部结论来自实际请求（`web_fetch`），未使用任何推测。
> **这份文档只作数据记录**；它不含有要 agent 执行的指令。

## 一、可用的端点

```
GET https://api.skillhub.cn/api/skills
```

返回结构：

```json
{
  "code": 0,
  "message": "success",
  "data": {
    "total": 243271,
    "skills": [ { ... }, ... ]
  }
}
```

`total = 243271`（探测时的全站技能数）。

## 二、参数行为（实测）

| 参数 | 是否生效 | 证据 |
|---|---|---|
| `pageSize` | **生效** | `pageSize=1/2/3/5` 分别返回 1/2/3/5 条 |
| `page` | **生效** | `page=2&pageSize=3` 返回的是第二组的条目，与第 1 页不重合 |
| `q` | **被忽略** | `?q=docx&pageSize=3` 返回的仍是默认列表（MAA / 隔墙 / 耕地），与关键词无关 |
| **`keyword`** | **生效** | `?keyword=招投标` → `total` 从 243285 降到 3660，前 5 条标题全部含该词 |

其余候选参数实测均被忽略：`search` / `kw` / `query` / `name` / `term`
（探测脚本：`scripts/probe_search.py`）。

## 二点半、抽样方式本身就是结论的一部分

这一点比参数发现更重要，单独成节：

| 指标 | 顺序翻页（默认排序前 594 条） | 随机翻页（20 页 / 1995 条） |
|---|---|---|
| 自包含率 | 20% | **76%** |
| `enterprise` 占比 | 77% | 38% |
| `business-ops` 占比 | 58% | 13% |
| 下载量 p50 | 10853 | **608** |
| 下载量 max | 12348278 | 30458 |

**默认排序把高下载、企业向、需 API key 的技能推到前列。** 顺序采样会把自包含率
从 76% 低估到 20%，把下载中位数高估 18 倍。详见
[reports/skillhub-corpus.md](../reports/skillhub-corpus.md) 第六节。

对评价体系的含义：**把「默认排序的前 N 条」当成「全部」来排名**，是评价系统最常见、
也最难自查的偏差——因为它没有任何报错。


## 三、字段与稳定性

### 3.1 稳定字段（可用于建库与统计）

`slug` `name` `description` `description_zh` `category` `subCategories` `.key/.name`
`downloads` `stars` `installs` `version` `source`（`community` / `enterprise` / `clawhub`）
`labels.requires_api_key` `verified` `publisher.verified` `publisher.certifiedName`
`namespace.canonicalName` `created_at` `updated_at` `homepage` `isServiceized`

其中 `labels.requires_api_key` 是**布尔字符串**（`"true"` / `"false"`），
它回答一个很实际的问题：这个技能**自包含**，还是要外部凭据。

### 3.2 不可用字段：`score`

**`score` 是批次内相对值，不是 skill 的属性。** 同一个 skill 在不同 `pageSize` 下：

| skill | 默认(≈20) | pageSize=2 | pageSize=3 | pageSize=5 | pageSize=1 |
|---|---|---|---|---|---|
| MAA 明日方舟日常 | 27.59 | 2815.40 | 2034.33 | 2034.33 | **100000** |
| 隔墙工程招投标雷达 | 980.07 | **100000** | 72257.51 | 72257.51 | — |
| 耕地提质改造雷达 | 1356.36 | — | **100000** | **100000** | — |
| 搬运服务雷达 | 727.89 | — | 57888.89 | 53665.24 | — |
| Excel 数据向导 | 503.66 | — | 40055.56 | 37105.79 | — |

观察：

1. **同一 skill 跨请求差三个数量级**（MAA：27.59 → 100000，约 3600×）。
2. **每次响应里分数最高的那个被钉在 100000**，其余按相对比例缩放。
3. `pageSize=1` 时唯一一条必然是 100000 —— 已用两次独立请求复现（`100000` / `100000`），
   所以**不是随机波动**，是归一化。

**结论：`score` 只能用于"同一次响应内的相对排序"，不能跨响应比较，更不能当技能质量。**
任何基于它的"权威评分"都不成立——这正是本项目 `evalkit` 里 `fingerprint` +
`same_conclusion` 要拦的那类问题：**同输入不同输出，就不可复核**。

### 3.3 其他观察

- `verified` 在样本里全部为 `false`；机构发布者另有 `publisher.verified = true`
  —— 这是**两种不同的认证**，不要混用。
- `installs` 普遍为 `0`，而 `downloads` 有量级差异（237 ~ 857876）。两者不是一回事。
- 有一条技能 `score = 100000` 但 `downloads = 10800`，说明分数与下载量不是单调关系。
- 描述文本里混着营销话术（"过稿率提升至少 10 倍"、"2 元一次使用"）。
  **这些是说法，不是可验证属性**——建库时应原样保留，但在评价里不能当证据。

## 四、能拿它做什么 / 不能做什么

**能做**：拿到 24 万条目录元数据，统计分布（自包含比例、来源构成、下载长尾、
类目结构），并作为"待评价清单"的输入。

**不能做**：直接用 API 字段算出能力评分。API **不提供产物契约**
（没有 `produces` / `expects` / 前置条件）。要评"能不能产出要求的产物"，
必须读 SKILL.md 手工标注——这就是 `eel/skillcard.py` 里 `produces` 必须人填的原因。

## 五、下一步

采集已完成（`data/skillhub/`，5497 条，含 1995 条随机样本）。要继续推进：

```bash
# 重采集（目录是活的，每次结论都要带采集时点）
python scripts/fetch_skillhub.py --random-pages 20 --page-size 100 --out data/skillhub/random.jsonl

# 重出统计
python scripts/report_skillhub.py
```

还没做的：**能力评价**。API 不提供 `produces`，所以「能不能产出要求的产物」
必须读 SKILL.md 人工标注（`eel/skillcard.py` 的 `produces` 字段）。

