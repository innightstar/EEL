"""EEL 复刻骨架（M0–M1）。

EEL = 资产进化层。三个动词：创造 / 优化 / 淘汰。
本包实现 M0（骨架）与 M1（可复现性）的承重部分：

- model     : 流元模型（点 / 流 / 入口条件）
- trace     : 完备的 trace schema（候选集、倾向分、效应句柄、gap、deviation）
- graph     : 图投影 + 两类边（invokes / affects）+ 引用完整性门禁
- closure   : 调用闭包 vs 效应闭包（R1 的那条补丁）
- runner    : 走路线 / 自由探索 / deviation
- evaluate  : 客观为主 + 人工可选（缺省时权重重归一）
- ablation  : 配对消融、空消融噪声地板、字典序裁决
- store     : git 资产仓（提交、按 commit 快照、完整性门禁）
- tools     : 玩具域（build 修复）
"""

from .model import (
    Action,
    Asset,
    AssetKind,
    AssetSet,
    Durability,
    Hypothesis,
    Precondition,
    Rationale,
    get_path,
)
from .trace import TraceRecord, Tracer, read_trace, usage_counts
from .verify import check_expects, describe_failures
from .graph import (
    AFFECTS,
    INVOKES,
    AssetGraph,
    advisories_report,
    build_graph,
    integrity_report,
    orphan_assets,
    unrouted_assets,
)
from .closure import ablation_unit, call_closure, closure_gap_report, effect_closure
from .runner import ExploreAgent, RunResult, Runner, pick_most_specific
from .evaluate import Outcome, combine_channels, evaluate
from .ablation import (
    NoiseFloor,
    PairedAblation,
    dead_asset_sweep,
    noise_floor,
    paired_ablation,
    summarize,
    verdict,
)
from .store import AssetStore
from .tools import Toolbox, demo_toolbox

__all__ = [
    "Action",
    "Asset",
    "AssetKind",
    "AssetSet",
    "Durability",
    "Hypothesis",
    "Precondition",
    "Rationale",
    "get_path",
    "TraceRecord",
    "Tracer",
    "read_trace",
    "usage_counts",
    "check_expects",
    "describe_failures",
    "AssetGraph",
    "AFFECTS",
    "INVOKES",
    "advisories_report",
    "build_graph",
    "integrity_report",
    "orphan_assets",
    "unrouted_assets",
    "ablation_unit",
    "call_closure",
    "effect_closure",
    "closure_gap_report",
    "ExploreAgent",
    "Runner",
    "RunResult",
    "pick_most_specific",
    "Outcome",
    "combine_channels",
    "evaluate",
    "NoiseFloor",
    "PairedAblation",
    "dead_asset_sweep",
    "noise_floor",
    "paired_ablation",
    "summarize",
    "verdict",
    "AssetStore",
    "Toolbox",
    "demo_toolbox",
]
