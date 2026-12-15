"""海马体：记忆的独立器官——只有它知道记忆怎么存、怎么找。

## 分层（你说的意识/大脑/执行器）

| 层 | 是谁 | 职责 |
|---|---|---|
| **意识** | 会话 Agent | 决定"想做什么"——包括"我想回忆点什么" |
| **大脑** | 行为层 / 门控 / 策略 / 海马体 | 决定"怎么做"——去哪找、怎么答 |
| **执行器** | 桌面/终端/web 工具 | 真的去做 |

之前的记忆是"散装的"：Agent 知道 jsonl 路径、知道字段、知道怎么 grep。
那不是"意识"，那是在让它**代替海马体干活**。

现在收口：

```
Agent: 我需要回忆「用户的项目名」「他讨厌的称呼方式」
   ↓  （只说需求，不说怎么找）
海马体: 检索 → 分需求返回 → 明确哪些没找到
   ↓
Agent: 拿到条目，继续说话
```

## 和海马体的相似处

- **不需要懂存储格式**（不用知道 JSONL/FTS/向量，只管问）
- **只返回相关的**（不返回全部，那叫 dump）
- **明确"没有"**（找不到 vs 不知道 是两件事）
- **写入也要过它**（记忆不是"随手改文件"）

## 工具面

```bash
python -m eel.hippocampus_cli recall --scope ... --need "用户的项目名称"
python -m eel.hippocampus_cli remember --scope ... --kind fact --key ... --value ...
```
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .memory import MemoryStore
from .memory_request import fulfil


@dataclass
class Hit:
    need: str
    id: str
    kind: str
    key: str
    value: str
    confidence: float
    source: str = "fts"

    def line(self) -> str:
        return (f"  - [{self.kind}] {self.key}：{self.value} "
                f"(conf {self.confidence})")

    def to_dict(self) -> dict[str, Any]:
        return {"need": self.need, "id": self.id, "kind": self.kind,
                "key": self.key, "value": self.value,
                "confidence": self.confidence, "source": self.source}


@dataclass
class Recall:
    hits: list[Hit] = field(default_factory=list)
    unmet: list[str] = field(default_factory=list)

    def by_need(self) -> dict[str, list[Hit]]:
        grouped: dict[str, list[Hit]] = {}
        for hit in self.hits:
            grouped.setdefault(hit.need, []).append(hit)
        return grouped

    def render(self) -> str:
        if not self.hits and not self.unmet:
            return "（没有可回忆的内容）"
        lines = ["[回忆]"]
        for need, hits in self.by_need().items():
            lines.append(f"关于「{need}」：")
            lines += [hit.line() for hit in hits]
        for need in self.unmet:
            lines.append(f"关于「{need}」：**没有找到**（记忆里没有相关条目）")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"hits": [h.to_dict() for h in self.hits],
                "unmet": self.unmet}


class Hippocampus:
    """记忆的对外接口：只暴露"回忆"和"记住"。"""

    def __init__(self, db_path: Path | str | None = None,
                 memory_root: Path | str = "runs/qq-bot/memory",
                 store: MemoryStore | None = None,
                 embedder: Any = None) -> None:
        self.store = store or MemoryStore(Path(memory_root))
        self.db_path = Path(db_path) if db_path else None
        self.embedder = embedder            # 本地 ONNX 小模型（可空）
        self._conn = None

    # ---- 内部 ----
    def _memory_db(self):
        if self._conn is not None:
            return self._conn
        if self.db_path is None or not self.db_path.exists():
            return None
        try:
            from . import db as _db

            self._conn = _db.connect(self.db_path)
        except Exception:
            self._conn = None
        return self._conn

    # ---- 回忆 ----
    def recall(self, scope: str, needs: list[str],
               kinds: list[str] | None = None, limit: int = 5,
               min_confidence: float = 0.0) -> Recall:
        result = Recall()
        cleaned = [n.strip() for n in needs if n and n.strip()]
        if not cleaned:
            return result

        conn = self._memory_db()
        found_any: dict[str, bool] = {need: False for need in cleaned}

        # 向量分支：语义检索（本地小模型，不花 token）
        if conn is not None and self.embedder is not None:
            try:
                from .embed import search as vector_search

                for need in cleaned:
                    for row in vector_search(conn, self.embedder, need,
                                             scope=scope, limit=limit):
                        if kinds and str(row.get("kind")) not in kinds:
                            continue
                        if float(row.get("confidence") or 0) < min_confidence:
                            continue
                        result.hits.append(Hit(
                            need=need, id=str(row["id"]),
                            kind=str(row["kind"]), key=str(row["key"]),
                            value=str(row["value"])[:300],
                            confidence=float(row["confidence"]),
                            source="vec"))
                        found_any[need] = True
            except Exception as exc:
                print(f"[海马体] 向量检索失败（退回关键词）：{exc}",
                      flush=True)

        if conn is not None:
            from . import db as _db

            for need in cleaned:
                try:
                    rows = _db.search(conn, need, scope=scope, limit=limit * 2)
                except Exception:
                    rows = []
                for row in rows:
                    if float(row.get("confidence") or 0) < min_confidence:
                        continue
                    if kinds and str(row.get("kind")) not in kinds:
                        continue
                    result.hits.append(Hit(
                        need=need, id=str(row.get("id") or ""),
                        kind=str(row.get("kind") or ""),
                        key=str(row.get("key") or ""),
                        value=str(row.get("value") or "")[:300],
                        confidence=float(row.get("confidence") or 0.5)))
                    found_any[need] = True
                    if sum(1 for h in result.hits if h.need == need) >= limit:
                        break

        # FTS 没命中的需求，退回 JSONL 的 bigram 相似度
        missing = [need for need in cleaned if not found_any[need]]
        if missing:
            bundle = fulfil({"needs": [
                {"about": need, "kinds": kinds or None,
                 "min_confidence": min_confidence, "limit": limit}
                for need in missing]}, self.store, scope)
            for hit in bundle.hits:
                result.hits.append(Hit(
                    need=hit.need, id=hit.memory.id, kind=hit.memory.kind,
                    key=hit.memory.key, value=hit.memory.value[:300],
                    confidence=hit.memory.confidence, source="lsm"))
                found_any[hit.need] = True

        # 去重（同一 id 在多需求里出现就保留第一条）
        seen: set[tuple[str, str]] = set()
        unique: list[Hit] = []
        for hit in result.hits:
            key = (hit.need, hit.id)
            if key in seen:
                continue
            seen.add(key)
            unique.append(hit)
        result.hits = unique
        result.unmet = [need for need in cleaned if not found_any[need]]
        return result

    # ---- 记住 ----
    def remember(self, scope: str, kind: str, key: str, value: str,
                 confidence: float = 0.6, name: str = "",
                 aliases: list[str] | None = None) -> tuple[Any, list[str]]:
        return self.store.add({
            "kind": kind, "key": key, "value": value,
            "confidence": confidence, "name": name or key,
            "aliases": aliases or []}, scope, source="hippocampus")
