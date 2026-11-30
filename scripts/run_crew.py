"""四层角色 + 子图合并 + 验收入库，跑一遍看全链。

链路：需求 → 拆解 → 执行（各交子图）→ 合并 → **验收** → 入库
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.crew import Requirement, RuleSubagent, Supervisor  # noqa: E402
from eel.store import AssetStore  # noqa: E402
from eel.subgraph import EXTERNAL  # noqa: E402
from eel.workspace import Workspace  # noqa: E402

WS = ROOT / "runs" / "crew"
STATE = ROOT / "runs" / "crew-state"


def structural_verify(assets, req) -> tuple[bool, list[str]]:
    """演示用的验收器：只查结构不变量，不跑真任务。

    真实验收应当把合并后的路线**拿去执行**，再和冻结基准对照
    （即走 `intake.adjudicate`）。这里明确标注它只是结构检查。
    """
    reasons: list[str] = []
    route = assets[assets.roots[0]]
    if len(route.children) < 2:
        reasons.append("合并后的路线少于 2 步")
    for child in route.children:
        flow = assets[child]
        if not (flow.why and flow.why.claim):
            reasons.append(f"{child} 没有 why.claim")
        if flow.action is None:
            reasons.append(f"{child} 没有工具")
    # 数据流：除 external 外，每条 read 必须被前序步骤写过
    produced = set(EXTERNAL)
    for child in route.children:
        flow = assets[child]
        for handle in flow.reads:
            if handle not in produced:
                reasons.append(f"{child} 读取 {handle!r} 但此前无人产出")
        produced.update(flow.writes)
    return (not reasons), reasons


def make_commit(store: AssetStore):
    def commit(assets, req) -> str:
        store.save_all(assets)
        return store.commit(f"crew: 合并子图入库（{req.get('task_class')}）")
    return commit


def main() -> None:
    # Windows 上 rmtree 可能因只读属性/句柄占用失败，先清属性再删
    for path in (WS, STATE):
        if path.exists():
            for item in path.rglob("*"):
                try:
                    item.chmod(0o666)
                except OSError:
                    pass
            shutil.rmtree(path, ignore_errors=True)
    WS.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)

    ws = Workspace(WS)
    store = AssetStore(STATE)
    store.init()

    sub = RuleSubagent()
    sup = Supervisor(ws, sub, sub, sub,
                     verify_graph=structural_verify,
                     commit_graph=make_commit(store))

    req = Requirement(
        task_class="xlsx-report",
        goal="把 sales.csv 做成对账报表",
        acceptance="明细/汇总两页齐全，数字与冻结基准逐格一致",
        constraints=["不得覆盖已有资产", "每阶段必须落盘"],
    )
    out = sup.run(req)

    print("=" * 76)
    print("四层角色 + 子图合并 + 验收入库")
    print("=" * 76)
    print(f"  执行：{out.describe()}")
    print(f"  产物：{ws.describe()}")
    print(f"  图判定：{out.detail.get('graph_verdict')}")
    print(f"  图摘要：{out.detail.get('graph')}")

    graph = ws.get("graph/0001").payload
    print(f"\n  合并顺序：")
    for fid in graph["order"]:
        print(f"    {fid}   ← {graph['provenance'][fid]}")

    if graph.get("commit"):
        print(f"\n  已入库 commit：{graph['commit'][:7]}")
        stored = store.load()
        print(f"  资产仓现有：{sorted(stored.assets)}")
        print(f"  路线：{stored[stored.roots[0]].children}")
    else:
        print("\n  未入库（验收未通过或没有验收器）")


if __name__ == "__main__":
    main()
