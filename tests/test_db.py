import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import db  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.memory_root = self.tmp / "memory"
        self.memory_root.mkdir(parents=True)
        self.db_path = self.tmp / "memory.db"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_jsonl(self, scope: str, records: list[dict]) -> None:
        path = self.memory_root / f"{scope}.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            for record in records:
                import json

                fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def rec(mid: str, key: str, value: str, superseded: str = "",
        kind: str = "fact", scope: str = "s1") -> dict:
    return {"id": mid, "kind": kind, "key": key, "value": value,
            "scope": scope, "confidence": 0.9, "created_at": "2026-12-13T23:00:00",
            "superseded_by": superseded, "schema": 2}


class TestSchema(Base):
    def test_connect_creates_tables(self):
        conn = db.connect(self.db_path)
        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        for table in ("memory", "memory_fts", "lore", "events"):
            self.assertIn(table, names)

    def test_wal_mode(self):
        conn = db.connect(self.db_path)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")


class TestRebuild(Base):
    def test_imports_rows_and_is_idempotent(self):
        self.write_jsonl("s1", [rec("m1", "fact/a", "夜航用 Rust")])
        conn = db.connect(self.db_path)
        first = db.rebuild(conn, self.memory_root)
        second = db.rebuild(conn, self.memory_root)
        self.assertEqual(first.rows, second.rows)
        self.assertEqual(second.rows, 1)

    def test_active_excludes_superseded(self):
        self.write_jsonl("s1", [
            rec("m1", "fact/a", "旧值", superseded="m2"),
            rec("m2", "fact/a", "新值")])
        conn = db.connect(self.db_path)
        result = db.rebuild(conn, self.memory_root)
        self.assertEqual(result.rows, 2)
        self.assertEqual(result.active, 1)

    def test_skips_corrupt_lines(self):
        path = self.memory_root / "s1.jsonl"
        path.write_text("{坏行\n", encoding="utf-8")
        self.write_jsonl("s1", [rec("m1", "k", "v")])
        conn = db.connect(self.db_path)
        self.assertEqual(db.rebuild(conn, self.memory_root).rows, 1)

    def test_stats_groups_by_scope(self):
        self.write_jsonl("s1", [rec("m1", "k", "v")])
        self.write_jsonl("s2", [rec("m2", "k", "v", scope="s2")])
        conn = db.connect(self.db_path)
        result = db.rebuild(conn, self.memory_root)
        self.assertEqual(set(result.scopes), {"s1", "s2"})


class TestSearch(Base):
    def setUp(self):
        super().setUp()
        self.write_jsonl("s1", [
            rec("m1", "fact/quorum", "哨兵 quorum 决定客观下线"),
            rec("m2", "fact/rust", "夜航用 Rust 写")])
        self.conn = db.connect(self.db_path)
        db.rebuild(self.conn, self.memory_root)

    def test_keyword_hit(self):
        rows = db.search(self.conn, "quorum", limit=5)
        self.assertTrue(rows)
        self.assertIn("quorum", rows[0]["value"])

    def test_scope_filter(self):
        self.assertEqual(db.search(self.conn, "quorum", scope="other"), [])

    def test_empty_query_returns_recent(self):
        rows = db.search(self.conn, "", limit=5)
        self.assertEqual(len(rows), 2)

    def test_bad_match_syntax_does_not_raise(self):
        rows = db.search(self.conn, '"" AND (', limit=5)
        self.assertIsInstance(rows, list)

    def test_superseded_not_returned(self):
        db.mark_superseded(self.conn, "m1", "m2")
        rows = db.search(self.conn, "quorum", limit=5)
        self.assertEqual(rows, [])


class TestWriteThrough(Base):
    def test_add_indexes(self):
        store = MemoryStore(self.memory_root, db_path=self.db_path)
        store.add({"kind": "fact", "key": "fact/a", "value": "夜航用 Rust"},
                  "s1")
        conn = db.connect(self.db_path)
        self.assertEqual(db.stats(conn).rows, 1)

    def test_supersede_updates_index(self):
        store = MemoryStore(self.memory_root, db_path=self.db_path)
        first, _ = store.add({"kind": "fact", "key": "fact/a",
                              "value": "旧值"}, "s1")
        store.mark_superseded(first, "m-new")
        conn = db.connect(self.db_path)
        row = conn.execute("SELECT superseded_by FROM memory WHERE id=?",
                           (first.id,)).fetchone()
        self.assertEqual(row[0], "m-new")

    def test_broken_db_does_not_break_memory(self):
        store = MemoryStore(self.memory_root,
                            db_path=self.tmp / "no" / "such" / "dir" / "x.db")
        memory, errors = store.add({"kind": "fact", "key": "k",
                                    "value": "v"}, "s1")
        self.assertEqual(errors, [])
        self.assertIsNotNone(memory)
        self.assertEqual(len(store.active("s1")), 1)

    def test_events_audit(self):
        conn = db.connect(self.db_path)
        db.log_event(conn, "cli", "rebuild", "187 行")
        count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
