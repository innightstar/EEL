"""Trace schema 与落盘。

这是整套系统里最承重的部分之一：没有完备的 trace，后面的归因全部无效。
关键字段（缺一个就会有一类失败不可观测）：

- candidates[] + propensity        → 归因可识别性（§8.4①）
- entry_basis                     → 入口判定依据，误进否则不可观测（§2.5）
- effect_handles                  → 效应闭包（§5.2）
- deviation                       → 误进 / 中途偏离的痕迹
- gap                             → 打点缺失（fail-open，但必须显式）
- asset_set_commit / model_version / evaluator_version → 跨版本可比性
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


REQUIRED_FIELDS = (
    "trace_id",
    "task_id",
    "seq",
    "asset_id",
    "candidates",
    "propensity",
    "chosen",
    "chosen_prob",
    "effect_handles",
    "gap",
    "deviation",
    "model_version",
    "asset_set_commit",
)


@dataclass
class TraceRecord:
    task_id: str
    seq: int

    # 决策位置
    point_id: str | None = None
    parent_point_id: str | None = None

    # 资产与来源
    asset_id: str | None = None
    asset_version: int | None = None
    asset_source: str | None = None  # internal / general / explore

    # 候选集与倾向分（归因可识别性的前提）
    candidates: list[str] = field(default_factory=list)
    propensity: dict[str, float] = field(default_factory=dict)
    chosen: str | None = None
    chosen_prob: float | None = None

    # 入口判定依据（误进的唯一观测口）
    entry_basis: dict[str, bool] = field(default_factory=dict)

    # 效应
    inputs_digest: str | None = None
    output_digest: str | None = None
    # 结论本体在哪：digest 只能证明"没被换过"，读不到内容；可交接必须有 ref
    artifact_ref: str | None = None
    effect_handles: list[str] = field(default_factory=list)

    # 后置条件（资产的 Q 部分）：让"工具假成功"与"误进"可见
    postcondition_ok: bool | None = None
    postcondition_detail: dict[str, Any] = field(default_factory=dict)

    # 这一步的上下文长度（估算 token）。面积 = Σ 该字段，是比步数更真的成本
    context_tokens: int = 0

    # 结果与置信
    outcome: str | None = None            # ok / fail / unknown
    confidence: float | None = None
    confidence_source: str | None = None  # objective / judge / human

    # 数据完整性
    gap: bool = False
    gap_reason: str | None = None
    deviation: bool = False
    deviation_reason: str | None = None

    # 版本指纹
    model_version: str = "unknown"
    asset_set_commit: str = "dev"
    evaluator_version: str = "dev"

    # 由 Tracer 统一填写，故放在末尾（dataclass 要求默认值字段在后）
    trace_id: str = ""

    # 单步耗时（毫秒）。超时判定靠它，不能只看总时长。
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def validate(self) -> list[str]:
        problems: list[str] = []
        d = self.to_dict()
        for name in REQUIRED_FIELDS:
            if name not in d:
                problems.append(f"missing field: {name}")
        if self.chosen and self.chosen not in self.candidates:
            problems.append(f"chosen {self.chosen!r} not in candidates")
        if self.candidates and not self.propensity:
            problems.append("candidates present but propensity empty")
        if self.propensity and abs(sum(self.propensity.values()) - 1.0) > 1e-6:
            problems.append(f"propensity does not sum to 1: {sum(self.propensity.values())}")
        if self.confidence is not None and not (0.0 <= self.confidence <= 1.0):
            problems.append(f"confidence out of range: {self.confidence}")
        return problems


class Tracer:
    """JSONL 落盘 + 内存缓存。

    设计约定：**源数据是 trace，不是分数**。分数可随时重算，trace 不可重造。
    """

    def __init__(self, path: Path | str, trace_id: str | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.trace_id = trace_id or uuid.uuid4().hex[:12]
        self.records: list[TraceRecord] = []

    def emit(self, record: TraceRecord) -> TraceRecord:
        record.trace_id = self.trace_id
        self.records.append(record)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
        return record

    def gap(self, task_id: str, seq: int, reason: str, **kw: Any) -> TraceRecord:
        """打点失败时 fail-open，但必须留痕。"""
        rec = TraceRecord(task_id=task_id, seq=seq, gap=True, gap_reason=reason, **kw)
        return self.emit(rec)

    def validation_report(self) -> list[str]:
        problems: list[str] = []
        for rec in self.records:
            for p in rec.validate():
                problems.append(f"seq={rec.seq}: {p}")
        return problems


def read_trace(path: Path | str) -> list[TraceRecord]:
    out: list[TraceRecord] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        out.append(TraceRecord(**json.loads(line)))
    return out


def usage_counts(records: Iterable[TraceRecord]) -> dict[str, int]:
    """命中计数——零归因淘汰的输入：从未被命中的内部资产就是死资产。"""
    counts: dict[str, int] = {}
    for rec in records:
        if rec.asset_id:
            counts[rec.asset_id] = counts.get(rec.asset_id, 0) + 1
    return counts
