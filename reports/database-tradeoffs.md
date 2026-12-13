# 记忆数据库：技术取舍

## 先量规模，再选架构

| 项 | 实测 |
|---|---|
| 记忆总行数 | 282（活跃 187） |
| 正文字符 | 12,007 |
| 设定集 | 2 条 |
| bot.log | 42 KB |

**这是一张表就能装下的量。** 所以选型的核心不是"能存多少"，而是
**事务性、可回退、可审计、备份容易**——这些才是我们真正会疼的地方。

## 暴力检索到底多慢（dim=512，精确余弦）

| N | top-5 耗时 | 内存 |
|---|---|---|
| 500 | 1.18 ms | 1 MB |
| 5,000 | 1.49 ms | 10 MB |
| 50,000 | 4.22 ms | 102 MB |
| 500,000 | 29.49 ms | 1 GB |

结论：**在 10 万条以内，精确检索比任何 ANN 索引都快且更准**。
ANN（HNSW/IVF）的意义是 10⁶ 以上。现在上向量库，是为不存在的问题付运维费。

## 选项对比

| 方案 | 事务 | 混合检索 | Windows | 运维 | 适合我们 |
|---|---|---|---|---|---|
| **SQLite + FTS5**（向量存 BLOB，暴力算） | ✅ ACID | ✅ FTS5 + 精确余弦 | ✅ 单文件 | 零 | **✅ 首选** |
| PostgreSQL + pgvector | ✅ | ✅ tsvector + HNSW | 要装服务 | 中 | 多用户/10⁶ 再说 |
| Chroma（RAG 库常用） | ⚠️ 弱 | ✅ | ✅ | 低 | ❌ 见下 |
| LanceDB | ⚠️ 部分 | ✅ | ✅ | 低 | 可作备选 |
| Qdrant | ✅ | ✅ | 要服务 | 中 | 只做向量、规模大时 |
| DuckDB | ✅ | ❌ 无 ANN（有 FTS） | ✅ | 零 | 做离线分析，不做线上 |
| JSONL + FAISS | ❌ | ⚠️ 自己拼 | ✅ | 低 | 现状的升级版，但没有事务 |
| Redis + RediSearch | ✅ | ✅ | ⚠️ 我们的 msys 版无模块 | 低 | ❌ 不可行 |

## 为什么"RAG 库"不够

你之前用的 RAG 库（LangChain / LlamaIndex + Chroma / FAISS）**不是数据库，是胶水**。
它的模型是"文档 → 切块 → 向量 → 检索"，缺的正是我们需要的：

| 我们需要 | RAG 库给的 |
|---|---|
| 事务（改一条不影响别的） | 无 |
| 历史可追（谁覆盖了谁） | 无 |
| 结构约束（kind/key/schema 版本） | 无 |
| 迁移（加字段） | 重灌索引 |
| 审计（这条为什么被召回） | 只有分数 |

它适合"把文档喂给模型"，不适合"维护一个有版本的世界模型"。
我们已经在 JSONL 上实现了 supersede + 整理 + 台账，迁到 RAG 库反而是降级。

## 推荐：SQLite 做真相，向量做派生

```
SQLite（唯一真相）
├── memory(id, scope, kind, key, name, value, confidence,
│          created_at, superseded_by, schema_version, aliases)
├── memory_fts  ← FTS5 全文索引（关键词/短查询）
├── memory_vec  ← 向量 BLOB（派生表，可随时重建）
├── lore(id, kind, key, name, attributes, cognition, ...)
└── events(at, actor, action, detail)  ← 审计
```

三条硬规则：

1. **只追加**：更新 = 插入新行 + 把旧行 `superseded_by` 指过去（现在就是这么做的）
2. **向量是派生物**：删了能重建，永远不是真相
3. **备份 = 拷一个文件**：`VACUUM INTO 'backup.db'`，比导出 JSONL 还简单

并发：开 WAL。bot 是唯一写者，哨兵只读 Redis，没有写冲突。

## 向量要不要现在就上

**建议先不上。** 理由：

- 现在 187 条活跃记录，关键词 + bigram 相似度已经够用（上次整理就靠它）
- 上向量要付三样成本：embedding 模型（bge-small-zh ≈100MB）、编码延迟、**评测**
- 没有评测就上向量，等于"感觉更聪明"，说不清好在哪

要上，就走这一步：**先建 30 条标注查询**（问题 + 期望召回的记忆 id），
用现有关键词检索跑出基线，再上向量对比。基线不打，不许上。

## 迁移路径

1. 建 schema + 导入脚本（JSONL → SQLite，保留 id 与 supersede 链）
2. **双写 7 天**：写 SQLite 的同时继续写 JSONL（JSONL 当冷备）
3. 读切换到 SQLite，JSONL 只写不读
4. 稳定后停双写，保留每日 `VACUUM INTO` 备份 + 每周 JSONL 导出

## 什么时候该换 Postgres

三个信号，出现任意两个再换：

- 记录 > 10⁵（暴力检索 >10ms）
- 多进程/多机器同时写
- 需要在库里做复杂查询（聚合、窗口、跨 scope 统计）

在那之前，Postgres 的运维成本（服务、备份、升级、端口、权限）都是纯支出。

## 待定的一个问题

embedding 用哪个模型？DeepSeek 没有 embedding API，所以只能本地：
`bge-small-zh-v1.5`（512 维，CPU 可跑）或 `bge-m3`（更强更慢）。
这个决定要等标注集建好再定，现在定是拍脑袋。
