"""四层角色跑一遍，把落盘链条打出来看。

演示的是"上下文靠磁盘传递"：每个执行层只看自己声明的输入，
所有阶段产物都可从上往下追溯。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.crew import Requirement, RuleSubagent, Supervisor  # noqa: E402
from eel.workspace import Workspace  # noqa: E402

WS = ROOT / "runs" / "crew"


def main() -> None:
    import shutil

    if WS.exists():
        shutil.rmtree(WS)
    ws = Workspace(WS)
    sub = RuleSubagent()
    sup = Supervisor(ws, sub, sub, sub)

    req = Requirement(
        task_class="xlsx-report",
        goal="把 sales.csv 做成对账报表",
        acceptance="明细/汇总两页齐全，数字与冻结基准逐格一致",
        constraints=["不得覆盖已有资产", "每阶段必须落盘"],
    )
    out = sup.run(req)
    print("=" * 74)
    print("四层角色执行")
    print("=" * 74)
    print(f"  结果：{out.describe()}")
    print(f"  产物：{ws.describe()}")

    print("\n  落盘清单（按阶段）：")
    for ref in ws.refs():
        art = ws.get(ref)
        ins = ",".join(art.inputs) or "（无）"
        print(f"    {ref:14s} ← {art.producer:10s} 输入: {ins}")

    print("\n  追溯：run/m2 一路追回需求")
    for art in ws.lineage("run/m2"):
        print(f"    {art.at}  {art.ref:12s} {art.producer}")
    print(f"\n  需求原文：{ws.get('req/0001').payload['goal']}")


if __name__ == "__main__":
    main()
