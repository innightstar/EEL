"""验证 EEL 的 L2（Redis）能真跑：put/get/TTL/keys。"""

import io
import sys
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.chatmem import RedisHot  # noqa: E402

hot = RedisHot()
print("连接：OK")

hot.put("probe:a", {"summary": "第一句", "ref": "turns/001"}, ttl_s=30)
print("写入后 get:", hot.get("probe:a"))
print("keys:", [k for k in hot.keys() if k.startswith("probe:")])

hot.put("probe:ttl", {"v": 1}, ttl_s=1)
time.sleep(1.4)
print("TTL 过期后 get:", hot.get("probe:ttl"), "（应为 None）")

hot.drop("probe:a")
print("drop 后 get:", hot.get("probe:a"), "（应为 None）")

# 走 TieredMemory：三层一起验
from eel.chatmem import MemoryConfig, TieredMemory  # noqa: E402
from eel.workspace import Workspace  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="eel-l2-"))
mem = TieredMemory("probe", Workspace(tmp / "cold"), hot,
                   MemoryConfig(keep_recent_turns=1, max_refs=2))
for i in range(5):
    mem.record("user", f"第 {i} 轮：这是一段用来撑爆 L1 的内容。" * 3)
print("stats:", mem.stats())
print("L1 行数:", len(mem.context_lines()))
print("L2 里的 turn 键:", [k for k in hot.keys() if k.startswith("turn-")][:5])
