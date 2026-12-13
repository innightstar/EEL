import io
import json
import subprocess
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = Path(".")
history = ROOT / "specs" / "eel-persona.history.jsonl"
persona = json.loads((ROOT / "specs" / "eel-persona.json").read_text(
    encoding="utf-8"))
lines = [json.loads(l) for l in history.read_text(encoding="utf-8").splitlines()
         if l.strip()]

if any(int(entry.get("to_version") or 0) == persona["version"] for entry in lines):
    print("v3 已有 history 记录，跳过")
else:
    commit = subprocess.run(["git", "rev-parse", "--short", "5e3e6fa"],
                            capture_output=True, text=True).stdout.strip()
    entry = {
        "at": "2026-12-13T22:20:00",
        "from_version": 2,
        "to_version": persona["version"],
        "from_digest": "74ab2c39bd85383f",
        "to_digest": "c203637120967664",
        "reason": "[amend] 主人只指 2651208410；每个账号是一个人，记忆按账号隔离",
        "commit": commit,
        "tag": "persona-v3",
        "backfilled": True,
        "note": "修正案提交时修正案通道还没写 history，事后补记",
    }
    with history.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print("已补记 v3：", entry["commit"], entry["tag"])

for line in history.read_text(encoding="utf-8").splitlines():
    if line.strip():
        item = json.loads(line)
        print(f"  v{item['from_version']} → v{item['to_version']}  "
              f"{item['reason'][:50]}  {item.get('commit', '')}")
