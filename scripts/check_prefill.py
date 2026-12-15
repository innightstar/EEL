import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

from eel.embed import OnnxEmbedder
from eel.memory import MemoryStore

store = MemoryStore(Path("runs/qq-bot/memory"),
                    db_path=Path("runs/qq-bot/memory.db"),
                    embedder=OnnxEmbedder())
query = "我之前说过希望你回话多长？"
print(f"查询：{query}")
print("── 本应注入 [已知] 的 top 8 ──")
for memory in store.search("private-2651208410", query, k=8):
    print(f"  {memory.key}：{memory.value[:60]}")
