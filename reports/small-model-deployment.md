# 小模型怎么接：本地部署 vs 再开一个 ACP 进程

## 先量机器

| 项 | 实测 |
|---|---|
| CPU | Ryzen 5 9600X，6 核 12 线程 |
| 内存 | 31.2 GB（空闲 15.7 GB） |
| 显卡 | AMD RX 9070 XT（Windows 下无 ROCm，实际可用算力有限） |
| 磁盘 | C 盘剩 13.3 GB |
| 本地推理框架 | **没有 ollama**，没有 torch / onnxruntime |
| 现有 ACP 进程 | 每个 `DeepSeek Harness.exe` 子进程约 260–300 MB |

## 关键区分：要看"小模型"是来干哪种活

| 活 | 例子 | 该选 |
|---|---|---|
| **打分/表示** | embedding、rerank、相似度 | **本地 ONNX** |
| **判断/推理** | 对抗校验、立场判断、改写 | **ACP 进程（还是云模型）** |

### 为什么打分该本地

- ACP 进程 = 同一类云模型 + 工具 + 上下文，**它不是"小模型"**，
  只是另一个 Agent。一次 rerank 2–4 秒、还要计费。
- 本地 ONNX 的 embedding：单条文本 CPU 上约 10–30 ms；
  rerank 10 条候选约 0.1–0.3 秒（量化后更快）。
- 记忆检索根本不需要"会推理的东西"，只需要一个稳定的打分函数。

### 为什么判断该 ACP

- 判断要用工具、要看上下文、要"说出理由"，小模型做不好。
- 现有 ACP 就够用；**额外再开一个 ACP 进程，收益是"独立上下文/隔离"，
  不是"更小的模型"**。

## 但打分真能本地跑吗（实测）

| 通道 | 结果 |
|---|---|
| huggingface.co | 直连超时 |
| hf-mirror.com | 可达但模型文件 403/502 |
| **modelscope.cn** | ✅ `Xenova/bge-small-zh-v1.5` 的 `onnx/model.onnx` 可下载 |
| modelscope.cn | ✅ `BAAI/bge-reranker-base` 的 `onnx/model.onnx` 可下载 |
| PyPI | 可达（之前装 fastembed 时 SSL 抽风，可重试） |

**结论：本机可以用 ONNX 跑本地小模型，只是要自己装 `onnxruntime` + `tokenizers`
并从 ModelScope 下权重**（绕开 HF 封锁）。

## 如果决定再开 ACP，有个必须注意的坑

现在的 `AcpServer` 用 `_prompt_lock` 把 prompt 串行（防止流式更新交错）。
**新 ACP 进程如果复用同一个 server，会跟聊天抢锁**——rerank 排队等于聊天延迟。
所以：
- 要么本地 ONNX（不进 ACP，零争用）
- 要么**独立的 AcpServer 实例**（多约 300 MB + 启动时间）

## 建议

1. **embedding / rerank 走本地 ONNX**（省 token、延迟低、离线可跑、稳定）
   - 先上 `bge-small-zh-v1.5`（embedding，512 维）
   - 需要提升 MRR 再上 `bge-reranker-base`（量化版）
2. **别为 rerank 再开第二个 ACP 进程**：那不是小模型，只是另一个云 Agent，
   又慢又要钱，还多一个进程。
3. **要再开 ACP，只用于"独立判断者"**（比如对抗校验），并给它**独立的 AcpServer + 独立锁**。

## 现实约束

- 本地 embedding 索引可重建，权重约 100 MB；reranker 量化后约 300 MB，
  13.3 GB 磁盘够用，但**别想在这台机器上跑本地 LLM**（7B 量化也要 4–8 GB 且 CPU 慢）。
- GitHub 上 `onnxruntime` 的 wheel 版本很多，装之前先测一次导入；
  装不上就退回"ACP 做判断"，别硬扛。
