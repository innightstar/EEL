import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

from eel import db
from eel.embed import OnnxEmbedder, search as vector_search

conn = db.connect(Path("runs/qq-bot/memory.db"))
rows = conn.execute(
    "SELECT id, scope, key, value, superseded_by, tier FROM memory "
    "WHERE key LIKE '%@人%' OR key LIKE '%点名%' OR value LIKE '%@%'").fetchall()
print("相关行：", len(rows))
for row in rows[:8]:
    print(" ", row[0][:10], row[1], row[2], "|", str(row[3])[:40],
          "| sup=", bool(row[4]), "| tier=", row[5])
present = conn.execute(
    "SELECT COUNT(*) FROM memory_vec WHERE id IN (SELECT id FROM memory "
    "WHERE key LIKE '%@人%')").fetchone()[0]
print("有向量的相关行：", present)

embedder = OnnxEmbedder()
for row in vector_search(conn, embedder, "助手能不能@别人", scope="group-263735866",
                         limit=15):
    print(f"  {row['score']:.3f} {row['key']}")
