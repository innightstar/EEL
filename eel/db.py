"""SQLite 记忆库：真相仍在 JSONL，这里是可以随时重建的查询索引。

## 为什么这么分

| 层 | 角色 | 坏了怎么办 |
|---|---|---|
| `runs/qq-bot/memory/*.jsonl` | **真相**：只追加、可审计、能 git diff | 不能坏（坏了丢历史） |
| `memory.db`（SQLite） | **索引**：结构化查询、FTS5 全文、统计 | 删掉重建，30 秒 |

把"真相"和"索引"分开，是为了让索引可以随便试错——加字段、换表结构、
甚至哪天换成 Postgres，都不动历史。

## 表

- `memory`：一条记录一行，`superseded_by` 非空表示已被覆盖
- `memory_fts`：FTS5 外部内容表，跟着 `memory` 走
- `lore`：设定集条目
- `events`：审计

## 三个不变式

1. **只追加**：更新 = 插新行，旧行标 `superseded_by`（不 UPDATE 旧值）
2. **重建幂等**：`rebuild()` 先清空再灌，跑几次结果一样
3. **不存向量**：187 条记录精确余弦 1ms，先不引 ANN
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS memory (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    name TEXT DEFAULT '',
    value TEXT NOT NULL,
    confidence REAL DEFAULT 0.5,
    source TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    superseded_by TEXT DEFAULT '',
    schema_version INTEGER DEFAULT 2,
    aliases TEXT DEFAULT '[]',
    tier TEXT DEFAULT 'hot',
    tier_changed_at TEXT DEFAULT '',
    hits INTEGER DEFAULT 0,
    last_access_at TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_memory_scope ON memory(scope);
CREATE INDEX IF NOT EXISTS idx_memory_key ON memory(scope, key);
CREATE INDEX IF NOT EXISTS idx_memory_live ON memory(scope, superseded_by);
CREATE INDEX IF NOT EXISTS idx_memory_tier ON memory(scope, tier);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    value, key, name,
    content='memory', content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory BEGIN
    INSERT INTO memory_fts(rowid, value, key, name)
    VALUES (new.rowid, new.value, new.key, new.name);
END;

CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, value, key, name)
    VALUES ('delete', old.rowid, old.value, old.key, old.name);
END;

CREATE TABLE IF NOT EXISTS lore (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    name TEXT DEFAULT '',
    aliases TEXT DEFAULT '[]',
    attributes TEXT DEFAULT '{}',
    cognition TEXT DEFAULT '',
    confidence REAL DEFAULT 0.6,
    updated_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS events (
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT DEFAULT ''
);
"""


@dataclass
class Stats:
    rows: int
    active: int
    scopes: dict[str, int]
    lore: int

    def render(self) -> str:
        parts = [f"总行数 {self.rows}", f"活跃 {self.active}",
                 f"设定 {self.lore}"]
        scopes = "，".join(f"{k}={v}" for k, v in sorted(self.scopes.items()))
        return "；".join(parts) + (f"（{scopes}）" if scopes else "")


def connect(path: Path | str) -> sqlite3.Connection:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
    except sqlite3.OperationalError:
        # 旧库缺新列：SCHEMA 里的索引会先失败（no such column: tier）。
        # 先补列，再把建表/建索引重跑一遍。
        _migrate(conn)
        conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """给已有表补新列。

    `CREATE TABLE IF NOT EXISTS` 对已存在的表不生效——加列必须显式 ALTER。
    实测：加了 tier/hits 之后旧库重建直接报错，因为列不存在。
    """
    wanted = {
        "tier": "TEXT DEFAULT 'hot'",
        "tier_changed_at": "TEXT DEFAULT ''",
        "hits": "INTEGER DEFAULT 0",
        "last_access_at": "TEXT DEFAULT ''",
    }
    existing = {row[1] for row in conn.execute("PRAGMA table_info(memory)")}
    for column, decl in wanted.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE memory ADD COLUMN {column} {decl}")
    conn.commit()


def rebuild(conn: sqlite3.Connection, memory_root: Path | str,
            lore_path: Path | str | None = None,
            reset: bool = True) -> Stats:
    """从 JSONL 全量重建。先清空再灌，幂等。"""
    root = Path(memory_root)
    if reset:
        # 不能直接 DELETE FTS5 外部内容表——会损坏索引（实测报
        # "database disk image is malformed"）。删 memory 时
        # AFTER DELETE 触发器会自动同步 FTS。
        conn.executescript("DELETE FROM memory; DELETE FROM lore;")
        conn.commit()

    rows = 0
    for path in sorted(root.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO memory(id, scope, kind, key, name, "
                "value, confidence, source, created_at, superseded_by, "
                "schema_version, aliases) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(record.get("id") or ""), str(record.get("scope")
                                                  or path.stem),
                 str(record.get("kind") or "fact"),
                 str(record.get("key") or ""), str(record.get("name") or ""),
                 str(record.get("value") or ""),
                 float(record.get("confidence") or 0.5),
                 str(record.get("source") or ""),
                 str(record.get("created_at") or ""),
                 str(record.get("superseded_by") or ""),
                 int(record.get("schema") or 2),
                 json.dumps(record.get("aliases") or [], ensure_ascii=False)))
            rows += 1

    if lore_path and Path(lore_path).exists():
        for line in Path(lore_path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO lore(id, kind, key, name, aliases, "
                "attributes, cognition, confidence, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (str(entry.get("id") or ""), str(entry.get("kind") or "thing"),
                 str(entry.get("key") or ""), str(entry.get("name") or ""),
                 json.dumps(entry.get("aliases") or [], ensure_ascii=False),
                 json.dumps(entry.get("attributes") or {}, ensure_ascii=False),
                 str(entry.get("cognition") or ""),
                 float(entry.get("confidence") or 0.6),
                 str(entry.get("updated_at") or "")))
    conn.commit()
    return stats(conn)


def stats(conn: sqlite3.Connection) -> Stats:
    rows = conn.execute("SELECT COUNT(*) FROM memory").fetchone()[0]
    live = conn.execute("SELECT COUNT(*) FROM memory WHERE superseded_by=''"
                        ).fetchone()[0]
    scopes = {row[0]: row[1] for row in conn.execute(
        "SELECT scope, COUNT(*) FROM memory WHERE superseded_by='' "
        "GROUP BY scope")}
    lore = conn.execute("SELECT COUNT(*) FROM lore").fetchone()[0]
    return Stats(rows=rows, active=live, scopes=scopes, lore=lore)


def search(conn: sqlite3.Connection, query: str, scope: str = "",
           limit: int = 8) -> list[dict[str, Any]]:
    """FTS5 关键词检索；查询为空时返回最近的活跃记录。"""
    live = "superseded_by='' AND tier IN ('hot','warm')"
    if not (query or "").strip():
        sql = ("SELECT * FROM memory WHERE " + live
               + (" AND scope=?" if scope else "")
               + " ORDER BY created_at DESC LIMIT ?")
        params: tuple[Any, ...] = ((scope, limit) if scope else (limit,))
        return [dict(row) for row in conn.execute(sql, params)]

    match = " OR ".join(f'"{term}"' for term in query.split() if term) or '""'
    sql = ("SELECT m.*, bm25(memory_fts) AS score FROM memory_fts "
           "JOIN memory m ON m.rowid = memory_fts.rowid "
           "WHERE memory_fts MATCH ? AND m.superseded_by='' "
           "AND m.tier IN ('hot','warm')"
           + (" AND m.scope=?" if scope else "")
           + " ORDER BY score LIMIT ?")
    params = ((match, scope, limit) if scope else (match, limit))
    try:
        return [dict(row) for row in conn.execute(sql, params)]
    except sqlite3.OperationalError:
        return []           # MATCH 语法出错时不炸，返回空


def upsert_memory(conn: sqlite3.Connection,
                  record: dict[str, Any], scope: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO memory(id, scope, kind, key, name, value, "
        "confidence, source, created_at, superseded_by, schema_version, "
        "aliases) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(record.get("id") or ""), scope,
         str(record.get("kind") or "fact"), str(record.get("key") or ""),
         str(record.get("name") or ""), str(record.get("value") or ""),
         float(record.get("confidence") or 0.5),
         str(record.get("source") or ""),
         str(record.get("created_at") or ""),
         str(record.get("superseded_by") or ""),
         int(record.get("schema") or 2),
         json.dumps(record.get("aliases") or [], ensure_ascii=False)))
    conn.commit()


def mark_superseded(conn: sqlite3.Connection, old_id: str,
                    by_id: str) -> None:
    """把旧记录标成被覆盖（索引层可以 UPDATE，真相层仍是追加）。"""
    conn.execute("UPDATE memory SET superseded_by=? WHERE id=?",
                 (by_id, old_id))
    conn.commit()


def log_event(conn: sqlite3.Connection, actor: str, action: str,
              detail: str = "") -> None:
    conn.execute("INSERT INTO events(at, actor, action, detail) "
                 "VALUES(?,?,?,?)",
                 (time.strftime("%Y-%m-%dT%H:%M:%S"), actor, action, detail))
    conn.commit()


def ensure_vec_schema(conn) -> None:
    """向量表：派生数据，可随时重建。"""
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS memory_vec (
        id TEXT PRIMARY KEY,
        model TEXT DEFAULT '',
        dim INTEGER DEFAULT 0,
        vec BLOB,
        updated_at TEXT DEFAULT ''
    );
    """)
    conn.commit()
