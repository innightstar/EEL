# 记忆衰减与淘汰

## 你的设想 vs 落地情况

| 层 | 你的设想 | 现在 |
|---|---|---|
| L1 上下文 | 会话窗口 | ✅ ACP 会话 + 每轮注入 top-k |
| L2 短期 | Redis | ✅ `memory:*`，TTL 7 天 |
| L3 长期 | SQL | ✅ JSONL 真相 + SQLite 索引 |
| **淘汰** | 逐渐淘汰 | ✅ **本轮补上**（降级，不删除） |

## 关键差异：记忆不是缓存

缓存可以 `evict`——删了下次重新算。记忆不行：**删掉的事实再也拿不回来**。

所以"淘汰"在这里是**降级**：

```
hot      每轮自动注入候选
warm     检索命中才注入
cold     不进自动注入，显式查才出现
archive  只留审计，不参与检索（文件行还在）
```

只有一种东西会真的退出检索：**超龄 + 低强度 + 从未被访问**，
而且也只是进 archive，JSONL 里的行永远不会被删。

## 强度公式

```
strength = confidence × 0.5^(days_idle / half_life) × (1 + ln(1 + hits))
```

- 默认半衰期 30 天
- `hits` 是"被命中/注入"的次数——**用一次就加固一次**，这是记忆和缓存最本质的区别
- 阈值：≥0.45 hot，≥0.18 warm，≥0.05 cold，否则 archive

## 三种东西永不衰减

| 例外 | 为什么 |
|---|---|
| `kind == "constraint"` | 硬约束（"不能泄密"）不会因为没人提就失效 |
| `pinned` | 显式钉住（设定、主人身份） |
| 整理后的主干 | 合并过的记录是知识骨架 |

## 实测（当前 94 条活跃）

```
活跃 94 条；变更 1 条：warm 1
  hot → warm  score=0.30  topic/天火魔龙菲尔摩杰格
```

只有一条降到 warm——因为所有记录都是今天建的，还没到衰减的时候。
**这是好事**：说明淘汰不会在数据新鲜时乱动。

## 踩到的坑

**旧库加列直接报错。** `CREATE TABLE IF NOT EXISTS` 对已存在的表不生效，
而 SCHEMA 里的 `CREATE INDEX ... ON memory(scope, tier)` 会先失败
（`no such column: tier`）。

修法：`connect()` 里先试 `executescript(SCHEMA)`，失败就 `ALTER TABLE` 补列，
再把 SCHEMA 重跑一遍。

## 用法

```bash
python -m eel.db_cli --rebuild        # 重建索引
python -m eel.decay_cli --report      # 看谁该降级
python -m eel.decay_cli --apply       # 执行降级
```

## 还没做

- **没有自动跑**：衰减要手动触发，没接进哨兵/定时任务
- **没有回填 `hits`**：历史检索没记账，现在的 hits 全是从零开始
- **`cold` 怎么捞回来**：目前只能手动查 SQLite，没有"想起某件事"的入口
- **半衰期 30 天是拍的**：没按真实使用频率校准过
