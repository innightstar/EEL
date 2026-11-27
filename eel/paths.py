"""路径记忆：把走过的路存下来，并按"有效性"优先选。

不做变异（不改资产），只做一件事：**同一个任务类下有多条路径时，选有效的
那条**。

三条设计约束，都是被前面踩过的坑逼出来的：

1. **按置信下界排序，不按通过率。** 1/1 的通过率是 100%，会压过 47/50 的 94%。
   用 Wilson 下界之后，1/1 的下界是 0.21——证据不足的路径天然排在后面。
2. **证据不够就不选。** `min_trials` 之下返回 None，让调用方回落到原路线，
   而不是赌一次侥幸。
3. **选择理由必须可追溯。** 返回 `why`，写进 trace；否则"为什么这次走了这条路"
   又会变成不可观测的隐式决定。

路径与资产的关系：**路径是候选，资产是承诺。** 一条路径只说明"这么走曾经成过"，
它没有 `why`（为什么应该成立），也没有 `expects`（它的 Q 是什么）。所以路径
不能直接被当资产调用，只能被**优先选择**。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import assertlang

from .trace import read_trace

# Wilson 区间用的 z 值（95%）
Z = 1.96


def wilson_lower(wins: int, trials: int, z: float = Z) -> float:
    """成功率的置信下界。

    这是"优先选有效路径"的核心口径：它惩罚样本少，而不是奖励运气好。
    trials=0 时返回 0——没跑过的东西不该有分数。
    """
    if trials <= 0:
        return 0.0
    p = wins / trials
    denom = 1 + z * z / trials
    centre = p + z * z / (2 * trials)
    margin = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials))
    return max(0.0, (centre - margin) / denom)


@dataclass
class PathCandidate:
    """一条走过的路。`steps` 是资产 id 序列——这是它唯一的结构。"""

    id: str
    task_class: str
    steps: list[str]
    entry: list[str] = field(default_factory=list)
    trials: int = 0
    wins: int = 0
    total_area: int = 0
    total_steps: int = 0
    traces: list[str] = field(default_factory=list)
    created_at: str = ""

    @property
    def signature(self) -> str:
        """同签名 = 同一类任务 + 同一串步骤 + 同一组入口条件。"""
        raw = "|".join([self.task_class, ">".join(self.steps), ";".join(sorted(self.entry))])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    @property
    def success_rate(self) -> float:
        return self.wins / self.trials if self.trials else 0.0

    @property
    def lower_bound(self) -> float:
        return wilson_lower(self.wins, self.trials)

    @property
    def mean_area(self) -> float:
        return self.total_area / self.trials if self.trials else 0.0

    def applies(self, state: dict[str, Any]) -> bool:
        """入口条件全部成立才适用。空 entry = 无条件适用（危险，尽量别写）。"""
        return all(assertlang.evaluate(assertlang.parse(p), state).ok for p in self.entry)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "task_class": self.task_class, "steps": list(self.steps),
            "entry": list(self.entry), "trials": self.trials, "wins": self.wins,
            "total_area": self.total_area, "total_steps": self.total_steps,
            "traces": list(self.traces), "created_at": self.created_at,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PathCandidate":
        return cls(
            id=raw["id"], task_class=raw["task_class"], steps=list(raw.get("steps") or []),
            entry=list(raw.get("entry") or []), trials=int(raw.get("trials", 0)),
            wins=int(raw.get("wins", 0)), total_area=int(raw.get("total_area", 0)),
            total_steps=int(raw.get("total_steps", 0)),
            traces=list(raw.get("traces") or []), created_at=raw.get("created_at", ""),
        )

    def describe(self) -> str:
        return (f"{'/'.join(self.steps)}  "
                f"{self.wins}/{self.trials} (下界 {self.lower_bound:.2f})  "
                f"均面积 {self.mean_area:.0f}")


# --------------------------------------------------------------------------
# 从执行记录提炼
# --------------------------------------------------------------------------


def extract(trace_path: Path | str, task_class: str) -> tuple[PathCandidate, bool] | None:
    """从一条 trace 提炼路径 + 是否成功。

    只收"真的按步骤走完且每步后置条件都成立"的记录。带 deviation 或 gap 的
    不算——那说明过程中有东西没被验证。
    """
    records = [r for r in read_trace(Path(trace_path)) if r.asset_id]
    if not records:
        return None
    steps = [r.asset_id for r in records if r.outcome != "skipped"]
    if len(steps) < 2:
        return None  # 一步不叫路径

    success = (
        all(r.postcondition_ok is True for r in records if r.outcome != "skipped")
        and not any(r.deviation or r.gap for r in records)
    )
    # 任务级入口条件：取第一条记录里成立的那些谓词
    entry = [p for p, ok in (records[0].entry_basis or {}).items()
             if ok and not p.startswith("any:")]
    candidate = PathCandidate(
        id=f"{task_class}-{hashlib.sha1('>'.join(steps).encode()).hexdigest()[:8]}",
        task_class=task_class,
        steps=steps,
        entry=entry,
        trials=1,
        wins=1 if success else 0,
        total_area=sum(r.context_tokens for r in records),
        total_steps=len(steps),
        traces=[str(trace_path)],
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    return candidate, success


# --------------------------------------------------------------------------
# 存储：同签名合并，不重复计数
# --------------------------------------------------------------------------


class PathStore:
    """按签名去重的路径库。一个候选一个 json 文件，git 可审。"""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def _path(self, signature: str) -> Path:
        return self.root / f"{signature}.json"

    def load(self) -> list[PathCandidate]:
        if not self.root.exists():
            return []
        out = []
        for path in sorted(self.root.glob("*.json")):
            out.append(PathCandidate.from_dict(json.loads(path.read_text(encoding="utf-8"))))
        return out

    def record(self, candidate: PathCandidate, success: bool) -> PathCandidate:
        """记一次结果。同签名合并计数——否则同一条路走 100 次会被当成 100 条路。"""
        self.root.mkdir(parents=True, exist_ok=True)
        sig = candidate.signature
        path = self._path(sig)
        if path.exists():
            stored = PathCandidate.from_dict(json.loads(path.read_text(encoding="utf-8")))
        else:
            stored = PathCandidate(
                id=f"path-{sig}", task_class=candidate.task_class,
                steps=list(candidate.steps), entry=list(candidate.entry),
                created_at=candidate.created_at
                or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        stored.trials += 1
        stored.wins += 1 if success else 0
        stored.total_area += candidate.total_area
        stored.total_steps += candidate.total_steps
        if candidate.traces:
            stored.traces.extend(t for t in candidate.traces if t not in stored.traces)
        path.write_text(json.dumps(stored.to_dict(), ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        return stored


# --------------------------------------------------------------------------
# 优先选择
# --------------------------------------------------------------------------


@dataclass
class Selection:
    chosen: PathCandidate | None
    why: str

    def __bool__(self) -> bool:
        return self.chosen is not None


# 下界差在这个范围内视为"并列"。理由与噪声地板一致：差异小于噪声时，谁高谁低
# 只是浮点抖动，不该决定胜负——那时应该按更省的走。
TIE_MARGIN = 0.05


def select(
    candidates: Iterable[PathCandidate],
    state: dict[str, Any],
    task_class: str,
    min_trials: int = 3,
) -> Selection:
    """在同一任务类里选有效路径。

    排序口径分两段，缺一不可：

    1. **下界差超过 TIE_MARGIN 才叫"更好"**，否则视为并列；
    2. 并列时**取更省的**（步骤少先于面积小）。

    只做第 1 段的话，两条下界 0.441 与 0.443 的路径会被浮点差分出胜负，
    而那点差异连噪声都算不上。
    """
    pool = [c for c in candidates if c.task_class == task_class and c.applies(state)]
    if not pool:
        return Selection(None, f"任务类 {task_class!r} 没有适用路径")

    eligible = [c for c in pool if c.trials >= min_trials]
    if not eligible:
        best = max(pool, key=lambda c: c.trials)
        return Selection(
            None,
            f"证据不足：{len(pool)} 条适用路径，最多只跑过 {best.trials} 次 "
            f"< 门槛 {min_trials}，不选（回落到原路线更安全）",
        )

    eligible.sort(key=lambda c: (-c.lower_bound, c.mean_area, c.id))
    top = eligible[0].lower_bound
    tied = [c for c in eligible if top - c.lower_bound <= TIE_MARGIN]
    # 并列内部：步骤少优先，其次面积小，最后才算下界
    chosen = min(tied, key=lambda c: (len(c.steps), c.mean_area, -c.lower_bound, c.id))

    rejected = [
        f"{'/'.join(c.steps)}(下界 {c.lower_bound:.2f}, {c.wins}/{c.trials})"
        for c in eligible if c is not chosen
    ]
    thin = [f"{'/'.join(c.steps)}({c.trials} 次)" for c in pool if c.trials < min_trials]
    why = (f"适用 {len(pool)} 条 → 合格 {len(eligible)} 条；"
           f"选中 {'/'.join(chosen.steps)}（下界 {chosen.lower_bound:.2f}, "
           f"{chosen.wins}/{chosen.trials}, {len(chosen.steps)} 步, "
           f"均面积 {chosen.mean_area:.0f}）")
    if len(tied) > 1:
        why += f"；{len(tied)} 条并列（下界差 ≤ {TIE_MARGIN}），取最省的"
    if rejected:
        why += f"；落选 {'，'.join(rejected)}"
    if thin:
        why += f"；证据不足未参与 {'，'.join(thin)}"
    return Selection(chosen, why)
