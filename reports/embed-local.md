# 本地 embedding 落地：bge-small-zh-v1.5 ONNX

## 决策回顾

「再开一个 ACP 进程」不是小模型，是另一个云 Agent（2–4 秒/次 + 计费 + 争锁）。
打分任务（embedding/rerank）不需要工具与推理，所以走**本地 ONNX**。

## 做了什么

1. `pip install onnxruntime tokenizers`（成功，PyPI 重试兜住了 SSL 抽风）
2. `scripts/download_embed.py` 从 **ModelScope** 下模型（绕开 HF 封锁）：
   - `Xenova/bge-small-zh-v1.5` 的 `onnx/model.onnx`（92 MB）+ `tokenizer.json`
   - 存 `models/bge-small-zh-v1.5/`，已加 `.gitignore`
3. `eel/embed.py`：
   - CLS pooling（BGE 中文的正确池化方式）、L2 归一化
   - query 侧加指令前缀「为这个句子生成表示以用于检索相关文章：」
   - 向量存 SQLite `memory_vec` 表（派生，可重建）
4. 接入 `Hippocampus`（`embedder` 参数）和 `hippocampus_cli --vector`

## 实测

```
dim 512，批量 3 条 7 ms
相似度：问法「他希望你回话有多长」
  与「回答长度控制规则」 0.480
  与「这儿的电费谁出」   0.209
```

检索（12 条改写问法评测集，与之前同一套）：

| 方案 | 命中@5 | MRR |
|---|---|---|
| 基线（FTS + bigram） | 41.7% (5/12) | 0.28 |
| LLM 查询扩展 | 100% (12/12，合并候选) | 0.57 |
| **本地向量** | **91.7% (11/12)** | **0.62** |
| 向量 + FTS（RRF） | 91.7% (11/12) | 0.62 |

**向量方案 MRR 最高**（排序质量最好），且 0 token、离线可跑。
没命中的那条是「你在群里能不能点名别人」→「助手无@人权限」：
模型没把「点名」跟「@」联系起来，加上查询扩展也没进 top-8。

## 踩到的坑

- **SQLite 索引是旧的**：记忆文件已涨到 369 行，索引还是 94 条。先 `db_cli --rebuild`，
  再 `embed_cli --build`，向量只建了 273 条（活跃）。
- **向量索引不会自动更新**：新记忆要重新 `--build` 才有向量（见下方待做）。

## 一个诚实提醒

评测集只有 12 条、且是我照着记忆库写的。91.7% 不能当成"线上一定准"，
只能说明：**本地向量在这个小样本上明显优于关键词**。

## 待做

- **增量建向量**：现在 `--build` 是全量重建；应该在新记忆写入时顺手算向量
- **rerank**：`bge-reranker-base` ONNX 在 ModelScope 也能下（约 1 GB），
  把 MRR 往上推；但现在 91.7%/0.62 已经够用，可以缓
- 扩评测集到 30+ 条，加入反例
- 若记忆量涨到几万条，换成 sqlite-vec / ANN（现在 273 条暴力余弦 1 ms）
