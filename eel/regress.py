"""任务回归训练：把一次（可能是半途的）执行回归成候选路线。

归档时调用的就是它。输入是 trace + 当时的资产集，输出是一个 Subgraph。
规则只有一条但很重要：**只收成功的步骤**。

失败步骤不进路线——它可能正是问题所在，把它写进"经验"等于把 bug 学进去。
失败信息应当进的是失败库（`recent_rejects` / 检查报告），不是路线。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .subgraph import MergeError, Step, Subgraph, merge
from .trace import read_trace


def prefix(trace_path: Path | str, assets) -> tuple[list[str], list[str]]:
    """从 trace 里取成功执行的资产序列。返回 (成功序列, 失败/跳过的序列)。"""
    good: list[str] = []
    bad: list[str] = []
    try:
        records = read_trace(Path(trace_path))
    except Exception:
        return good, bad
    for rec in records:
        asset_id = getattr(rec, "asset_id", None)
        if not asset_id:
            continue
        ok = getattr(rec, "postcondition_ok", False) and \
            getattr(rec, "outcome", "") not in ("failed", "skipped")
        (good if ok else bad).append(asset_id)
    return good, bad


def to_subgraph(asset_ids: Iterable[str], assets, *, task_id: str,
                agent: str = "archive-regression") -> Subgraph:
    """把资产序列拼成子图。缺资产时跳过并记录，不静默补。"""
    steps: list[Step] = []
    produced: set[str] = set()
    missing: list[str] = []
    for asset_id in asset_ids:
        asset = assets.assets.get(asset_id)
        if asset is None or asset.action is None:
            missing.append(asset_id)
            continue
        steps.append(Step(id=asset_id, tool=asset.action.tool,
                          reads=list(asset.reads), writes=list(asset.writes),
                          expects=list(asset.expects or []),
                          claim=(asset.why.claim if asset.why else ""),
                          args=dict(asset.action.args or {})))
        produced.update(asset.writes)
    sub = Subgraph(agent=agent, module=task_id, steps=steps,
                   inputs=[], outputs=sorted(produced))
    return sub


def archive_model(trace_path: Path | str, assets, *, task_id: str,
                  task_class: str, out_dir: Path | str) -> dict[str, Any]:
    """归档的核心：trace → 子图 → 合并校验 → 落候选（**不入库**）。"""
    good, bad = prefix(trace_path, assets)
    sub = to_subgraph(good, assets, task_id=task_id)
    record: dict[str, Any] = {
        "task_id": task_id,
        "task_class": task_class,
        "steps_ok": len(good),
        "steps_bad": len(bad),
        "bad": sorted(set(bad)),
        "provenance": "archive-regression",
        "candidate": sub.to_dict(),
        "merge": "",
        "error": "",
    }
    route_id = f"route.archive-{task_id}"
    try:
        merged, report = merge([sub], route_id=route_id, task_class=task_class)
    except MergeError as exc:
        record["error"] = str(exc)
    else:
        record["merge"] = report.describe()
        record["order"] = report.order
        record["flows"] = len(merged.assets) - 1

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{task_id}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    record["path"] = str(path)
    return record
