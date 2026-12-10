"""以监管层身份把 v2 草案注入 L0（升版本 + 留痕），并展示历史。"""

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.persona import load, update  # noqa: E402

LIVE = ROOT / "specs" / "eel-persona.json"
DRAFT = ROOT / "specs" / "eel-persona.v2-draft.json"

draft = json.loads(DRAFT.read_text(encoding="utf-8"))
changes = {key: draft[key] for key in
           ("identity", "audience", "character", "style", "invariants",
            "banned", "sources") if key in draft}

before = load(LIVE)
print(f"注入前：v{before.version} digest={before.digest}")

after = update(LIVE, changes=changes,
               reason="切到鲸鱼娘人设：本版定位是对话沉淀，非研究型 Agent；"
                      "形象取民间二创，保留全部不变量",
               supervisor=True)
print(f"注入后：v{after.version} digest={after.digest}")

history = LIVE.with_name(LIVE.stem + ".history.jsonl")
entries = [json.loads(line) for line in
           history.read_text(encoding="utf-8").splitlines() if line.strip()]
print(f"\n历史共 {len(entries)} 条：")
for entry in entries:
    print(f"  {entry['at']}  v{entry['from_version']}→v{entry['to_version']}  "
          f"{entry['from_digest'] or '(无)'} → {entry['to_digest']}")
    print(f"    理由：{entry['reason']}")
