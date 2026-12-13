# SQLite 记忆索引：已落地

## 分层（关键）

| 层 | 文件 | 角色 | 坏了怎么办 |
|---|---|---|---|
| 真相 | `runs/qq-bot/memory/*.jsonl` | 只追加、可 diff、可审计 | 不能坏 |
| 索引 | `runs/qq-bot/memory.db` | 结构化查询 + FTS5 全文 | **删掉重建** |

索引是**派生**的：`rebuild()` 从 JSONL 全量重灌，跑几次结果一样。

## 表

| 表 | 内容 |
|---|---|
| `memory` | 一条记录一行；`superseded_by` 非空 = 已被覆盖 |
| `memory_fts` | FTS5 外部内容表，触发器自动同步 |
| `lore` | 设定集条目 |
| `events` | 审计（谁在什么时候重建/查询） |

## 实测

```
重建：总行数 187；活跃 94；设定 2
      （group=37，private-2651208410=33，private-3203882717=24）

查询「灯塔 项目」：
  [entity] topic/=灯塔  用户小林在做名为「灯塔」的项目。（score -4.18）
  [fact] fact/project.name  灯塔（score -3.44）
  [fact] fact/project.灯塔.language  Go（score -3.26）

再跑一次重建：行数/活跃数完全一致（幂等）
```

`memory.db` 180 KB。全量重建 <1 秒。

## 写穿（可选，默认关）

`MemoryStore(root, db_path=...)` 打开后，每次 `add()` 会同步写索引，
`mark_superseded()` 也同步。**索引写失败只打一行日志，不影响记忆本身**——
真相永远在 JSONL。

## 踩到的坑

**直接 `DELETE FROM memory_fts` 会损坏索引。**
FTS5 外部内容表不能当普通表删，实测报 `database disk image is malformed`。
正确做法：只 `DELETE FROM memory`，让 `AFTER DELETE` 触发器同步 FTS。

## 用法

```bash
python -m eel.db_cli --rebuild            # 重建（幂等）
python -m eel.db_cli --stats              # 统计
python -m eel.db_cli --query "哨兵 quorum" --scope group-263735866
```

## 还没做

- **没有定时重建**：现在要手动跑。接进哨兵或每天一次更省心。
- **没有向量列**：按测量，10 万条以内精确余弦 1–4ms，ANN 不划算。
- **没有迁移到 SQLite 做真相**：双写和读切换都还没做，现在只是索引。
- **FTS5 分词**：用的是默认分词器，中文按字节切，效果一般；
  要提升得上 `simple`/`trigram` 分词或外挂 jieba。
