# SkillHub 语料统计

> 生成方式：`python scripts/report_skillhub.py`（数据由 `scripts/fetch_skillhub.py` 采集）。
> 全站总量 243285（采集时点），样本见下表。**只用稳定字段；`score` 已在采集阶段丢弃。**

## 一、样本与自包含率

| 组 | 全站命中 | 采集 | 自包含 | 需 API key | 机构发布者认证 |
|---|---|---|---|---|---|
| 全站顺序样本 | 243285 | 594 | 116 (20%) | 478 | 455 |
| 全站随机翻页抽样 | 243285 | 1995 | 1523 (76%) | 472 | 756 |
| 关键词 excel | 4119 | 581 | 453 (78%) | 128 | 152 |
| 关键词 word | 4504 | 582 | 500 (86%) | 82 | 74 |
| 关键词 pdf | 5781 | 575 | 462 (80%) | 113 | 73 |
| 关键词 ppt | 3057 | 579 | 492 (85%) | 87 | 91 |
| 关键词 test | 2547 | 591 | 530 (90%) | 61 | 111 |

## 二、全站样本的类目与来源

| 维度 | 分布 |
|---|---|
| 来源 | enterprise 455 / clawhub 91 / community 48 |
| 类目 | business-ops 342 / data-analysis 80 / professional 34 / ai-agent 25 / dev-programming 23 / office-efficiency 21 |
| 下载量 | p50 10853 · p90 104704 · max 12348278 |

**三个值得注意的结论：**

1. **企业向主导**：`enterprise` 占 77%，`business-ops` 类目占 58%。这个市场的主体不是「开发者工具」，是「招投标 / 商机雷达」这类业务技能。
2. **多数不自包含**：80% 的技能需要外部 API key，意味着评价它们之前得先有凭据——可评样本被大幅压缩。
3. **下载长尾极陡**：p50 只有 10853，max 到 12348278，相差三个数量级。用下载量做质量代理会严重失真。

## 三、各关键词组的热门技能（按下载量 top 5）

### 全站随机翻页抽样（全站命中 243285，采集 1995）

| 技能 | 类目 | 下载 | 自包含 |
|---|---|---|---|
| Openclaw Agent Optimize | ai-agent | 30458 | 是 |
| 房产信息查询 | professional | 19837 | 是 |
| 量化策略研发实验室 | professional | 19174 | 是 |
| Akshare Stock 1.0.1 | data-analysis | 12460 | 是 |
| 混元生视频能力 | design-media | 11539 | 否 |

### 关键词 excel（全站命中 4119，采集 581）

| 技能 | 类目 | 下载 | 自包含 |
|---|---|---|---|
| 培训工坊 | education | 5016367 | 是 |
| 腾讯文档 TENCENT DOCS | office-efficiency | 2726113 | 否 |
| WPS Office 全家桶 | office-efficiency | 1210554 | 是 |
| kdocs skill | office-efficiency | 624086 | 否 |
| smart-charts | data-analysis | 427135 | 是 |

### 关键词 word（全站命中 4504，采集 582）

| 技能 | 类目 | 下载 | 自包含 |
|---|---|---|---|
| 培训工坊 | education | 5016367 | 是 |
| 腾讯文档 TENCENT DOCS | office-efficiency | 2726113 | 否 |
| WPS Office 全家桶 | office-efficiency | 1210554 | 是 |
| kdocs skill | office-efficiency | 624086 | 否 |
| 深知公文写作 | office-efficiency | 611241 | 否 |

### 关键词 pdf（全站命中 5781，采集 575）

| 技能 | 类目 | 下载 | 自包含 |
|---|---|---|---|
| 培训工坊 | education | 5016367 | 是 |
| 全网搜索 | knowledge-management | 1078876 | 是 |
| kdocs skill | office-efficiency | 624086 | 否 |
| PDF和图片文字提取 | office-efficiency | 503398 | 否 |
| 办公文档三件套（Word/Excel/PDF） | office-efficiency | 376785 | 是 |

### 关键词 ppt（全站命中 3057，采集 579）

| 技能 | 类目 | 下载 | 自包含 |
|---|---|---|---|
| 培训工坊 | education | 5016367 | 是 |
| WPS Office 全家桶 | office-efficiency | 1210554 | 是 |
| ppt-generator-skill | office-efficiency | 1045533 | 是 |
| PPT master | office-efficiency | 724264 | 是 |
| kdocs skill | office-efficiency | 624086 | 否 |

### 关键词 test（全站命中 2547，采集 591）

| 技能 | 类目 | 下载 | 自包含 |
|---|---|---|---|
| agent-browser | ai-agent | 276539 | 是 |
| 记忆管家 V4.4.1 | ai-agent | 261942 | 是 |
| Playwright 网页自动化工具 | dev-programming | 104359 | 是 |
| Playwright Cli | dev-programming | 84518 | 是 |
| Playwright Cli Skills | dev-programming | 57279 | 是 |

## 四、这批数据能支撑什么、不能支撑什么

**能**：全站层面的分布结论（来源、类目、自包含率、下载长尾）、候选清单、按类目筛选待评价对象。

**不能**：技能能力评分。API 不提供产物契约（没有 `produces`），所以「能不能产出要求的产物」仍需读 SKILL.md 人工标注（见 `eel/skillcard.py`）。

## 五、采集时的两个观察

- **翻页有重叠**：6 页 × 100 条，累计唯一 594 条（丢 6 条重复）。翻页边界不稳定，做全量采集时需要以 `slug` 去重。
- **`total` 会变**：一小时前 243271，采集时 243285。任何「全站统计」都要带采集时点。

## 六、最重要的发现：抽样方式本身就是结论的一部分

同一个平台，两种采样，两个世界：

| 指标 | 顺序翻页（默认排序前 594 条） | 随机翻页（20 页 / 1995 条） |
|---|---|---|
| 自包含率 | 20% | **76%** |
| `enterprise` 占比 | 77% | 38% |
| `business-ops` 占比 | 58% | 13% |
| 下载量 p50 | 10853 | **608** |
| 下载量 max | 12348278 | 30458 |

**默认排序不是随机分布。** 它把高下载、企业向、需 API key 的技能推到前列：
顺序采样会把自包含率从 76% 低估到 20%，把下载中位数高估 **18 倍**。

这条对评价体系的含义很直接：**任何「这个市场是什么样」的结论，必须同时说明抽样方式**——否则就是错的。而且这不止是市场的问题：把「默认排序的前 N 条」当成「全部」来排名，是评价系统最常见、也最难自查的偏差。

顺带一个推论：随机样本里下载量最大值只有 30458，而顺序样本里出现 12348278 级别的技能——说明**目录顶部有强推广位**，头部不等于随机质量。
