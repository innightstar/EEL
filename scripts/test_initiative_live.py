"""实测主动开口：用 --dry-run 让它只生成不发送，看由头与文本质量。"""

import io
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.acpclient import AcpBackedChat, AcpServer, AcpSessions  # noqa: E402
from eel.initiative import InitiativeConfig  # noqa: E402
from eel.initiative_loop import Ticker  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402
from eel.persona import load as load_persona  # noqa: E402

import tempfile

patch = ROOT / "specs" / "acp-image.patch.yml"
server = AcpServer(init_timeout=120, patch=patch)
print("ACP 就绪，image:", server.image_supported)

sessions = AcpSessions(server, Path(tempfile.mkdtemp(prefix="init-")))
persona = load_persona(ROOT / "specs" / "eel-persona.json")
memory = MemoryStore(ROOT / "runs" / "qq-bot" / "memory")
chat = AcpBackedChat("group-263735866", sessions, persona=persona,
                     memory=memory, memory_call=None)

context = ["菲尔摩杰格：今天好热啊，空调都坏了",
           "雪山守护者：确实，热死了",
           "菲尔摩杰格：我这边 35 度"]
memories = [m.value for m in memory.active("private-2651208410")][:5]

config = InitiativeConfig(probability=1.0, min_idle_s=0, cooldown_s=0,
                          max_per_day=3, quiet_hours=(0, 0), window_s=60)

sent: list[str] = []
ticker = Ticker(config=config,
                state_path=Path(tempfile.mkdtemp()) / "state.json",
                chat_for=lambda peer: chat,
                send=lambda peer, text: sent.append(text),
                context_for=lambda peer: context,
                memory_for=lambda peer: memories,
                groups=["group-263735866"], rng=random.Random(3),
                dry_run=True)

for attempt in range(2):
    print(f"\n--- 第 {attempt + 1} 次机会 ---")
    decision = ticker.tick("group-263735866")
    print("seed:", decision.seed, "| fire:", decision.fire)
    if sent:
        print("生成的文本：")
        print("  " + sent[-1][:300])

server.close()
