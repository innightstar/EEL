"""本地 embedding：bge-small-zh-v1.5 的 ONNX 推理（CPU）。

## 为什么本地

- 打分任务（embedding/rerank）不需要 Agent，不需要工具，不需要推理
- 本地：单条 10–30 ms、零 token、离线可用
- ACP：那是另一个云 Agent，2–4 秒一次 + 计费

## 重要细节

- BGE 中文用 **CLS pooling**（取 `[CLS]` 位置），不是 mean pooling
- 检索时 query 侧要加指令前缀，document 侧不加；否则召回会掉一截
- 输出做 L2 归一化，cosine 就变成点积

模型文件放在 `models/bge-small-zh-v1.5/`（不进 git）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable

import numpy as np

QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
DEFAULT_DIR = Path("models/bge-small-zh-v1.5")


class OnnxEmbedder:
    def __init__(self, model_dir: Path | str = DEFAULT_DIR,
                 max_length: int = 512) -> None:
        from tokenizers import Tokenizer
        import onnxruntime as ort

        directory = Path(model_dir)
        if not (directory / "model.onnx").exists():
            raise FileNotFoundError(
                f"缺少模型：{directory / 'model.onnx'}（先跑 scripts/download_embed.py）")
        self.directory = directory
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_length)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        self.session = ort.InferenceSession(
            str(directory / "model.onnx"),
            providers=["CPUExecutionProvider"])
        self.input_names = [item.name for item in self.session.get_inputs()]
        self.dim = int(self.session.get_outputs()[0].shape[-1] or 512)

    def encode(self, texts: Iterable[str], query: bool = False,
               batch_size: int = 16) -> np.ndarray:
        items = [str(text or "") for text in texts]
        if not items:
            return np.zeros((0, self.dim), dtype=np.float32)
        if query:
            items = [QUERY_INSTRUCTION + item for item in items]

        vectors: list[np.ndarray] = []
        for start in range(0, len(items), batch_size):
            batch = items[start:start + batch_size]
            encodings = self.tokenizer.encode_batch(batch)
            ids = np.array([e.ids for e in encodings], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encodings],
                            dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            feeds = {k: v for k, v in feeds.items()
                     if k in self.input_names}
            output = self.session.run(None, feeds)[0]
            cls = output[:, 0, :]                  # BGE：CLS pooling
            norms = np.linalg.norm(cls, axis=1, keepdims=True)
            vectors.append(cls / np.maximum(norms, 1e-8))
        return np.vstack(vectors).astype(np.float32)

    def encode_one(self, text: str, query: bool = False) -> np.ndarray:
        return self.encode([text], query=query)[0]


def cosine_matrix(query: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """两边都已归一化，cosine = 点积。"""
    if not len(matrix):
        return np.zeros((0,), dtype=np.float32)
    return matrix @ query


def load_vectors(conn) -> tuple[list[str], np.ndarray]:
    """从 SQLite 读向量矩阵（派生表，可重建）。"""
    from . import db as _db

    _db.ensure_vec_schema(conn)
    rows = conn.execute(
        "SELECT id, dim, vec FROM memory_vec ORDER BY id").fetchall()
    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)
    ids = [row[0] for row in rows]
    matrix = np.vstack([np.frombuffer(row[2], dtype=np.float32)
                        for row in rows])
    return ids, matrix.astype(np.float32)


def save_vectors(conn, model: str, records: list[tuple[str, np.ndarray]],
                 ) -> None:
    from . import db as _db

    _db.ensure_vec_schema(conn)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    for ident, vector in records:
        conn.execute(
            "INSERT OR REPLACE INTO memory_vec(id, model, dim, vec, "
            "updated_at) VALUES(?,?,?,?,?)",
            (ident, model, int(vector.shape[0]),
             vector.astype(np.float32).tobytes(), stamp))
    conn.commit()


def build_index(conn, embedder: "OnnxEmbedder", model_name: str = "bge-small-zh-v1.5",
                batch_size: int = 32) -> int:
    """给所有活跃记忆建向量索引。返回条数。"""
    from . import db as _db

    _db.ensure_vec_schema(conn)
    rows = conn.execute(
        "SELECT id, key, value FROM memory WHERE superseded_by=''").fetchall()
    if not rows:
        return 0
    texts = [f"{row[1]}：{row[2]}" for row in rows]
    vectors = embedder.encode(texts, query=False, batch_size=batch_size)
    save_vectors(conn, model_name,
                 [(row[0], vectors[i]) for i, row in enumerate(rows)])
    return len(rows)


def search(conn, embedder: "OnnxEmbedder", query: str, scope: str = "",
           limit: int = 8, model_name: str = "bge-small-zh-v1.5") -> list[dict]:
    """向量检索：返回按相似度排序的记忆行。"""
    from . import db as _db

    ids, matrix = load_vectors(conn)
    if not ids:
        return []
    vector = embedder.encode_one(query, query=True)
    scores = cosine_matrix(vector, matrix)
    order = np.argsort(-scores)[:limit * 3]

    rows: list[dict] = []
    for index in order:
        ident = ids[int(index)]
        row = conn.execute(
            "SELECT id, scope, kind, key, name, value, confidence, "
            "superseded_by, tier FROM memory WHERE id=?", (ident,)).fetchone()
        if row is None or row[7] or row[8] == "archive":
            continue
        if scope and row[1] != scope:
            continue
        rows.append({"id": row[0], "scope": row[1], "kind": row[2],
                     "key": row[3], "name": row[4], "value": row[5],
                     "confidence": row[6], "score": float(scores[int(index)])})
        if len(rows) >= limit:
            break
    return rows


MODEL_NAME = "bge-small-zh-v1.5"


def ensure_vectors(conn, embedder: "OnnxEmbedder",
                   model_name: str = MODEL_NAME,
                   batch_size: int = 32) -> int:
    """补漏：给"活跃但没有向量"的记忆补算向量。返回补了几条。

    启动时跑一次、探索循环每轮跑一次——这样不会出现"新记忆搜不到"。
    """
    from . import db as _db

    _db.ensure_vec_schema(conn)
    rows = conn.execute(
        "SELECT id, key, value FROM memory "
        "WHERE superseded_by='' AND id NOT IN "
        "(SELECT id FROM memory_vec WHERE model=?)", (model_name,)).fetchall()
    if not rows:
        return 0
    texts = [f"{row[1]}：{row[2]}" for row in rows]
    vectors = embedder.encode(texts, query=False, batch_size=batch_size)
    save_vectors(conn, model_name,
                 [(row[0], vectors[i]) for i, row in enumerate(rows)])
    return len(rows)
