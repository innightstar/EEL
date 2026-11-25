"""一次性迁移：给所有资产补 invalid_when 字段（显式失效边界）。"""

import json
from pathlib import Path

NODES = Path(__file__).resolve().parent.parent / "assets" / "nodes"
ORDER = [
    "id", "kind", "entry", "why", "action", "expects", "reads", "writes",
    "children", "safe_to_explore", "durability", "origin", "invalid_when",
    "version", "notes",
]


def main() -> None:
    for path in sorted(NODES.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "invalid_when" in raw:
            print("skip   ", raw["id"])
            continue
        raw["invalid_when"] = []
        raw["version"] = raw.get("version", 1) + 1
        out = {k: raw[k] for k in ORDER if k in raw}
        path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("patched", raw["id"], "v" + str(raw["version"]))


if __name__ == "__main__":
    main()
