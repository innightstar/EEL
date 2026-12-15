import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

from eel import db
from eel.embed import OnnxEmbedder, search as vector_search
from eel.semantic import make_expander

conn = db.connect(Path("runs/qq-bot/memory.db"))
embedder = OnnxEmbedder()
query = sys.argv[1] if len(sys.argv) > 1 else "你在群里能不能点名别人"
expand = make_expander()
variants = [query] + expand(query)
print("变体：", variants)

score: dict[str, float] = {}
rows: dict[str, dict] = {}
for variant in variants:
    for rank, row in enumerate(
            vector_search(conn, embedder, variant, scope="group-263735866",
                          limit=8), start=1):
        key = row["id"]
        score[key] = score.get(key, 0) + 1.0 / (60 + rank)
        rows.setdefault(key, row)
ordered = sorted(score, key=lambda ident: -score[ident])
for index, ident in enumerate(ordered[:8], start=1):
    row = rows[ident]
    mark = " <== 目标" if "无@人权限" in row["key"] else ""
    print(f"{index}. {row['key']}  (score {score[ident]:.4f}){mark}")
