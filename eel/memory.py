"""记忆：格式、双写、检索、注入。

## 为什么要有格式

之前 L2 里只有 `exchange:*`（每轮交换的热引用），**没有任何"记忆"**——
agent 不会主动记，也不知道该记成什么形状。

所以先把"一条记忆"定死：

```json
{"id": "mem-20261211T0230-4f2a", "kind": "preference",
 "key": "称呼", "value": "主人", "scope": "user:2651208410",
 "confidence": 0.9, "source": "turn-…", "created_at": "…",
 "supersedes": "", "ttl_s": null}
```

`kind` 只允许五种：`fact`（事实）/ `preference`（偏好）/ `decision`（决定）/
`constraint`（约束，比 preference 硬）/ `entity`（人、项目、别名）。

`key` 是去重与覆盖的依据：同一个 scope 下同一个 key 只保留最新一条
（旧的不删，标 `superseded_by`，可追溯"改过什么"）。

## 双写与落盘规则

| 层 | 形态 | 规则 |
|---|---|---|
| L3 | `<root>/<scope>.jsonl` 只追加 | 真相源；覆盖靠新记录 + `superseded_by` |
| L2 | Redis `memory:<scope>:<key>` TTL 7 天 | 镜像，加速读；丢了不影响真相 |

## 注入

存了不注入等于没存。每轮把 top-k（scope 匹配 + 最近更新）渲染成
`[已知] …` 块放进 prompt。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KINDS = ("fact", "preference", "decision", "constraint", "entity")
MAX_VALUE = 300


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _norm(text: str) -> str:
    """归一化：去标点空白，用于判断"是不是同一条"。"""
    return "".join(ch for ch in str(text).lower()
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _bigrams(text: str) -> set[str]:
    norm = _norm(text)
    return {norm[i:i + 2] for i in range(len(norm) - 1)} or {norm}


def _similar(a: str, b: str, threshold: float = 0.6) -> bool:
    """两条内容是不是在说同一件事。

    用字符 bigram 的 Jaccard：中文没有空格，词级不可用；
    完全相等的归一化字符串又太严（"使用 Rust" vs "是用 Rust 写的"）。
    """
    left, right = _bigrams(a), _bigrams(b)
    if not left or not right:
        return False
    inter = len(left & right)
    union = len(left | right)
    return union > 0 and inter / union >= threshold


def _ident(scope: str, key: str, value: str) -> str:
    raw = f"{scope}|{key}|{value}|{time.time()}".encode()
    return "mem-" + hashlib.sha256(raw).hexdigest()[:16]


@dataclass
class Memory:
    id: str
    kind: str
    key: str
    value: str
    scope: str
    confidence: float = 0.5
    source: str = ""
    created_at: str = ""
    superseded_by: str = ""
    ttl_s: int | None = None
    # 人物/事物：key 用 QQ 号或规范名，这里单独存**可读名称**与别名。
    # 名字会变、会重名、会被拆；key 不变。
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    schema: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "key": self.key,
                "name": self.name, "aliases": list(self.aliases),
                "schema": self.schema,
                "value": self.value, "scope": self.scope,
                "confidence": round(self.confidence, 2),
                "source": self.source, "created_at": self.created_at,
                "superseded_by": self.superseded_by, "ttl_s": self.ttl_s}

    def line(self) -> str:
        """注入用的单行。"""
        return f"- [{self.kind}] {self.key}：{self.value}"


def validate(record: dict[str, Any]) -> list[str]:
    """校验一条候选记忆。返回错误列表（空 = 合法）。"""
    errors: list[str] = []
    kind = str(record.get("kind") or "")
    if kind not in KINDS:
        errors.append(f"kind 非法：{kind!r}（允许 {KINDS}）")
    key = str(record.get("key") or "").strip()
    if not key:
        errors.append("key 不能为空")
    elif len(key) > 40:
        errors.append("key 太长（>40）")
    value = str(record.get("value") or "").strip()
    if not value:
        errors.append("value 不能为空")
    elif len(value) > MAX_VALUE:
        errors.append(f"value 太长（>{MAX_VALUE}）")
    try:
        confidence = float(record.get("confidence", 0.5))
    except (TypeError, ValueError):
        errors.append("confidence 不是数字")
    else:
        if not 0.0 <= confidence <= 1.0:
            errors.append("confidence 必须在 0..1")
    return errors


def make(record: dict[str, Any], scope: str, source: str = "") -> Memory:
    return Memory(id=_ident(scope, str(record["key"]), str(record["value"])),
                  kind=str(record["kind"]),
                  key=str(record["key"]).strip(),
                  value=str(record["value"]).strip()[:MAX_VALUE],
                  scope=scope,
                  confidence=float(record.get("confidence", 0.5)),
                  source=source, created_at=_now(),
                  ttl_s=record.get("ttl_s"),
                  name=str(record.get("name") or ""),
                  aliases=list(record.get("aliases") or []),
                  schema=int(record.get("schema") or 2))


@dataclass
class MemoryStore:
    root: Path
    hot: Any = None                  # RedisHot / FileHot，可空
    hot_ttl_s: int = 7 * 24 * 3600
    db_path: Path | None = None      # SQLite 索引（派生，可丢）

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        # SQLite 只是索引：连不上就只用 JSONL，绝不阻塞记忆
        self._db = None
        if self.db_path:
            try:
                from . import db as _db

                self._db = _db.connect(Path(self.db_path))
            except Exception as exc:
                print(f"[DB] 索引不可用（{exc}），只用 JSONL", flush=True)

    # ---- 读写 ----
    def _path(self, scope: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_:" else "_" for c in scope)
        return self.root / f"{safe}.jsonl"

    def all(self, scope: str) -> list[Memory]:
        path = self._path(scope)
        if not path.exists():
            return []
        # 文件是只追加的：同一 id 会出现多次（原始行 + 覆盖行）。
        # 必须按 id 折叠、后写的胜出，否则 active 会把"已被覆盖的旧版本"算进来。
        folded: dict[str, Memory] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            memory = Memory(**{k: raw.get(k) for k in (
                "id", "kind", "key", "value", "scope", "created_at")},
                confidence=float(raw.get("confidence") or 0.5),
                source=str(raw.get("source") or ""),
                superseded_by=str(raw.get("superseded_by") or ""),
                ttl_s=raw.get("ttl_s"),
                name=str(raw.get("name") or ""),
                aliases=list(raw.get("aliases") or []),
                schema=int(raw.get("schema") or 2))
            folded[memory.id] = memory
        return list(folded.values())

    def active(self, scope: str) -> list[Memory]:
        """未被覆盖的记忆。"""
        return [m for m in self.all(scope) if not m.superseded_by]

    def add(self, record: dict[str, Any], scope: str,
            source: str = "", force: bool = False
            ) -> tuple[Memory | None, list[str]]:
        """写入一条记忆。返回 (记忆, 错误)。同 key 的旧记录会被标成被覆盖。

        `force=True` 跳过"内容相似就不写"的去重——整理/迁移 key 时必须跳过，
        否则新记录被旧值挡住，等于白改（实测踩过：key 迁移全部静默失败）。
        """
        errors = validate(record)
        if errors:
            return None, errors

        memory = make(record, scope, source)
        path = self._path(scope)

        # 值级去重：抽取器每次给的 key 可能不同（"夜航技术栈：Rust" vs
        # "夜航使用 Rust 语言"），只按 key 去重会存出一堆同义记录。
        for existing in self.active(scope):
            if force:
                break
            if existing.kind == memory.kind and _similar(existing.value,
                                                        memory.value):
                return existing, []
        lines: list[str] = []
        for existing in self.active(scope):
            if existing.key != memory.key:
                continue
            if existing.value == memory.value:
                return existing, []        # 完全重复，不写
            existing.superseded_by = memory.id
            lines.append(json.dumps(existing.to_dict(), ensure_ascii=False))

        if lines:
            # 覆盖是"追加一条覆盖记录"，不改历史文件
            with path.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(memory.to_dict(), ensure_ascii=False) + "\n")

        if self.hot is not None:
            try:
                self.hot.put(f"memory:{scope}:{memory.key}",
                             memory.to_dict(), ttl_s=self.hot_ttl_s)
            except Exception:
                pass                       # L2 只加速，失败不影响真相
        self._index(memory)
        return memory, []

    # ---- 索引（派生，可丢） ----
    def _index(self, memory: "Memory") -> None:
        if self._db is None:
            return
        try:
            from . import db as _db

            _db.upsert_memory(self._db, memory.to_dict(), memory.scope)
        except Exception as exc:
            print(f"[DB] 索引写入失败（不影响记忆）：{exc}", flush=True)

    def mark_superseded(self, old: "Memory", by_id: str) -> None:
        """把旧记录标成被覆盖：JSONL 追加一行，同时更新索引。"""
        old.superseded_by = by_id
        with self._path(old.scope).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(old.to_dict(), ensure_ascii=False) + "\n")
        if self._db is not None:
            try:
                from . import db as _db

                _db.mark_superseded(self._db, old.id, by_id)
            except Exception:
                pass

    # ---- 检索与注入 ----
    def search(self, scope: str, query: str = "", k: int = 8) -> list[Memory]:
        """按 scope + 关键词命中 + 最近更新排序。没有检索词就按时间倒序。"""
        items = self.active(scope)
        if query:
            terms = [t for t in query if t.strip()]
            scored = []
            for memory in items:
                haystack = f"{memory.key}{memory.value}"
                hits = sum(1 for term in terms if term and term in haystack)
                scored.append((hits, memory.created_at, memory))
            scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
            items = [row[2] for row in scored]
        else:
            items = sorted(items, key=lambda m: m.created_at, reverse=True)
        return items[:k]

    def render_block(self, scope: str, query: str = "", k: int = 8) -> str:
        items = self.search(scope, query, k)
        if not items:
            return ""
        lines = ["[已知]（来自记忆层，不确定时以当前对话为准）"]
        lines += [m.line() for m in items]
        return "\n".join(lines)


def describe_for_agent(store: "MemoryStore", scope: str,
                       repo: Path | None = None) -> str:
    """告诉 agent 记忆在哪、用什么工具查/写。

    只注入 `[已知]` 不够：注入是按关键词挑的，没命中它就以为"没有"。
    所以再给一个**确定的工具**（命令行），读写都过校验——
    比让它自己 grep 或直接改 jsonl 可靠。
    """
    path = store._path(scope).resolve()
    root = store.root.resolve()
    work = (repo or Path.cwd()).resolve()
    return (
        f"[记忆层] scope={scope}，共 {len(store.active(scope))} 条活跃记忆，"
        f"数据在 {path}\n"
        f"  用法：**抛出你要什么**，工具把条目送回，不要逐条翻文件：\n"
        f"    python -m eel.memory_cli need --scope {scope} "
        f"--root \"{root}\" --need \"用户的项目名\" --need \"部署位置\"\n"
        f"  （可选 --kinds fact,entity 过滤类别；--min-confidence 0.6 只看高置信；"
        f"--json 取结构化输出）\n"
        f"  返回按需求分组，并明确哪些需求**没找到**——没找到就是记忆里没有，"
        f"不要猜。\n"
        f"  上面的 [已知] 只是自动预取的几条；缺什么就先 need 一次再答。"
    )
