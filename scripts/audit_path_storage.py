"""一次性审计：trace 里到底存了什么，它能不能当资产用。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import AssetSet, Asset
from eel.runner import Runner
from eel.tools import demo_toolbox
from eel.trace import read_trace


def main() -> None:
    assets = AssetSet.load(ROOT / "assets" / "nodes")
    runner = Runner(assets, demo_toolbox(), run_dir=ROOT / "runs" / "audit")
    res = runner.run({"id": "audit", "state": {"repo": "demo", "build": "broken",
                                               "cause": "missing_dep"}})
    records = read_trace(res.trace_path)

    print("trace 里的路径（asset 序列）：")
    for rec in records:
        print(f"  seq={rec.seq} asset={rec.asset_id} "
              f"postcondition_ok={rec.postcondition_ok} outcome={rec.outcome}")

    print()
    print("trace 一步携带的字段：")
    payload = {k: v for k, v in records[0].to_dict().items()
               if v not in (None, [], {}, "")}
    for key in sorted(payload):
        print(f"  {key} = {str(payload[key])[:60]}")

    print()
    print("资产需要携带的字段：")
    print("  " + ", ".join(f.name for f in Asset.__dataclass_fields__.values()))

    missing = set(Asset.__dataclass_fields__) - set(payload)
    print()
    print("trace 无法直接提供的资产字段：", sorted(missing))


if __name__ == "__main__":
    main()
