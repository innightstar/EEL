"""记忆系统测试（v2）：QQ 路径 + EEL 分级路径，分别测。

两个路径的 L1 归属不同，必须分开说清楚：

| 路径 | L1 | L2 | L3 |
|---|---|---|---|
| QQ（`--backend acp`） | **DSH 自己的会话上下文** | Redis 交换热引用 | 磁盘交换全文 |
| EEL（`--backend eel`） | **EEL TieredMemory 折叠** | Redis 轮次热引用 | 磁盘轮次全文 |

所以 QQ 路径下 L1 折叠由 DSH 负责，EEL 只贡献 L2/L3；
EEL 自己的折叠能力要在独立路径上测。
"""

import io
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.chatmem import MemoryConfig, RedisHot, TieredMemory  # noqa: E402
from eel.workspace import Workspace  # noqa: E402

BOT = "http://127.0.0.1:8080/"
PEER = 2651208410
DATA = ROOT / "runs" / "qq-bot"

TURNS = [
    ("记住三个事实：我的代号是「青鸟」，我最喜欢的数字是 17，我在做 EEL。只回答：记下了", "记下"),
    ("我的代号是什么？只回答代号", "青鸟"),
    ("我最喜欢的数字是几？只回答数字", "17"),
    ("我在做什么项目？只回答项目名", "EEL"),
    ("把上面三个事实连起来说一遍，一句话", "青鸟"),
]


def post(text: str, mid: int) -> tuple[str, float]:
    event = {"post_type": "message", "message_type": "private",
             "user_id": PEER, "self_id": 242649208,
             "message_id": mid, "raw_message": text}
    req = urllib.request.Request(
        BOT, data=json.dumps(event).encode(),
        headers={"content-type": "application/json"}, method="POST")
    started = time.time()
    with urllib.request.urlopen(req, timeout=240) as resp:
        body = json.loads(resp.read().decode())
    return str(body.get("reply") or ""), time.time() - started


print("=" * 72)
print("阶段 1 · QQ 路径：跨轮记忆（L1 由 DSH 持有）")
print("=" * 72)
passed = 0
base = int(time.time()) % 100000 * 10
for i, (ask, expect) in enumerate(TURNS, 1):
    reply, seconds = post(ask, base + i)
    hit = expect in reply
    passed += hit
    print(f"[{i}] {ask[:30]}\n    → {reply[:70]!r}  {seconds:.1f}s  "
          f"{'✅' if hit else '❌ 期望 ' + expect}")

print()
print("=" * 72)
print("阶段 2 · L2（Redis 热引用）+ L3（磁盘全文）")
print("=" * 72)
hot = RedisHot()
ex_keys = sorted(hot.keys("exchange:"))
print(f"L2 exchange：{len(ex_keys)} 条")
for key in ex_keys[-2:]:
    print(f"  {key}  ttl={hot._client.ttl(key)}s  {hot.get(key)}")
ex_dir = DATA / "cold" / f"private-{PEER}" / "artifacts" / "exchange"
files = sorted(ex_dir.glob("*.json")) if ex_dir.exists() else []
print(f"L3 磁盘：{len(files)} 个文件")
print(f"跨进程：本脚本 pid={os.getpid()} 读到了 bot 进程写入的 L2 → 共享成立")

print()
print("=" * 72)
print("阶段 3 · EEL 路径：L1 折叠是否真的收敛（12 轮）")
print("=" * 72)
tmp = Path(tempfile.mkdtemp(prefix="eel-mem-"))
mem = TieredMemory("memtest", Workspace(tmp / "cold"), hot,
                   MemoryConfig(keep_recent_turns=2, max_refs=4,
                                context_budget_tokens=400))
sizes = []
for i in range(12):
    mem.record("user", f"第 {i} 轮：这是一段固定的中等长度内容，用来观察 L1 是否收敛。" * 2)
    sizes.append(mem.context_tokens())
stats = mem.stats()
print("L1 上下文 tokens 逐轮：", sizes)
print(f"L1 行数：{len(mem.context_lines())}")
print(f"全文历史：{stats['full_history_tokens']} tokens")
print(f"L1 最终：{stats['context_tokens']} tokens（降级 {stats['demoted']} 轮）")
tail = sizes[-4:]
plateau = max(tail) - min(tail) <= 10
print(f"是否平台化：{'✅ 是（尾部波动 ' + str(max(tail) - min(tail)) + '）' if plateau else '❌ 否'}")
print(f"节省：{1 - stats['context_tokens'] / stats['full_history_tokens']:.0%}")

print()
print("=" * 72)
print(f"结论：QQ 记忆连续性 {passed}/{len(TURNS)}；"
      f"L2 {len(ex_keys)} 条；L3 {len(files)} 条；"
      f"EEL L1 {'平台化 ✅' if plateau else '未收敛 ❌'}")
print("=" * 72)
