"""产出物层：结论可交接。

三种存储各管一件事，不能混：

| 存什么 | 读者 | 生命周期 |
|---|---|---|
| 资产 | 机器 | 长期，可迭代 |
| trace | 机器（归因/淘汰） | **训练期，可剪枝** |
| **artifact** | **人（接手/追溯/验收）** | 长期，**不可剪** |

关键不对称：trace 训练完可以抽样丢弃，artifact 不能——人的追溯需求不可预测。

两条纪律：

1. **默认本地，被引用即升级。** 高价值是事后才浮现的，前置判断等于在信息最少时
   做决定。判断无信息，引用有信息。
2. **失败/放弃的证据强制归档。** 否则选择性归档会系统性丢掉反例来源，形成
   "只存成功 → 边界写不准 → 误进变多 → 更多失败被丢"的退化。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .task import TaskContract


LOCAL = "local"
ARCHIVE = "archive"

CONCLUSION = "conclusion"
EVIDENCE = "evidence"

# 这些终态的产出物必须归档：它们是反例与追溯的唯一来源
FORCED_ARCHIVE_STATES = frozenset({"failed", "abandoned", "revert"})


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


@dataclass
class ArtifactRef:
    id: str
    name: str
    kind: str
    task_id: str
    digest: str
    produced_at: str
    asset_set_commit: str
    env_fingerprint: str
    tier: str = LOCAL
    terminal_state: str = ""
    refs: int = 0
    task_class: str = ""  # 回流通道按任务类聚合，产物得知道自己属于哪一类

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "task_id": self.task_id,
            "digest": self.digest,
            "produced_at": self.produced_at,
            "asset_set_commit": self.asset_set_commit,
            "env_fingerprint": self.env_fingerprint,
            "tier": self.tier,
            "terminal_state": self.terminal_state,
            "refs": self.refs,
            "task_class": self.task_class,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ArtifactRef":
        return cls(
            id=raw["id"],
            name=raw["name"],
            kind=raw.get("kind", CONCLUSION),
            task_id=raw.get("task_id", ""),
            digest=raw["digest"],
            produced_at=raw.get("produced_at", ""),
            asset_set_commit=raw.get("asset_set_commit", "dev"),
            env_fingerprint=raw.get("env_fingerprint", "dev"),
            tier=raw.get("tier", LOCAL),
            terminal_state=raw.get("terminal_state", ""),
            refs=int(raw.get("refs", 0)),
            task_class=raw.get("task_class", ""),
        )


class ArtifactStore:
    """文件系统实现。索引是 jsonl，产物分 local / archive 两层。"""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.local_dir = self.root / "local"
        self.archive_dir = self.root / "archive"
        self.index_path = self.root / "index.jsonl"

    # ---- 写 ----

    def put(
        self,
        *,
        task_id: str,
        name: str,
        content: str,
        kind: str = CONCLUSION,
        asset_set_commit: str = "dev",
        env_fingerprint: str = "dev",
        terminal_state: str = "",
        produced_at: str | None = None,
        task_class: str = "",
    ) -> ArtifactRef:
        digest = _sha(content)
        ref = ArtifactRef(
            id=f"{task_id}-{name}-{digest[:8]}",
            name=name,
            kind=kind,
            task_id=task_id,
            digest=digest,
            produced_at=produced_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            asset_set_commit=asset_set_commit,
            env_fingerprint=env_fingerprint,
            tier=LOCAL,
            terminal_state=terminal_state,
            task_class=task_class,
        )
        self.local_dir.mkdir(parents=True, exist_ok=True)
        (self.local_dir / ref.id).write_text(content, encoding="utf-8")
        self._append(ref)
        return ref

    def _append(self, ref: ArtifactRef) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.index_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ref.to_dict(), ensure_ascii=False) + "\n")

    # ---- 读 ----

    def index(self) -> list[ArtifactRef]:
        if not self.index_path.exists():
            return []
        out: list[ArtifactRef] = []
        for line in self.index_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(ArtifactRef.from_dict(json.loads(line)))
        return out

    def find(self, ref_id: str) -> ArtifactRef | None:
        for ref in self.index():
            if ref.id == ref_id:
                return ref
        return None

    def path_of(self, ref: ArtifactRef) -> Path | None:
        for base in (self.archive_dir, self.local_dir):
            candidate = base / ref.id
            if candidate.exists():
                return candidate
        return None

    def read(self, ref: ArtifactRef) -> str:
        path = self.path_of(ref)
        if path is None:
            raise FileNotFoundError(f"artifact {ref.id} 不在任何层")
        return path.read_text(encoding="utf-8")

    def verify(self, ref: ArtifactRef) -> bool:
        """内容未被替换：digest 一致。"""
        try:
            return _sha(self.read(ref)) == ref.digest
        except FileNotFoundError:
            return False

    # ---- 分层 ----

    def _rewrite_index(self, refs: Iterable[ArtifactRef]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.index_path.open("w", encoding="utf-8") as fh:
            for ref in refs:
                fh.write(json.dumps(ref.to_dict(), ensure_ascii=False) + "\n")

    def promote(self, ref_id: str) -> ArtifactRef:
        """本地 → 归档。文件移动 + 索引状态更新。"""
        refs = self.index()
        target: ArtifactRef | None = None
        for ref in refs:
            if ref.id != ref_id:
                continue
            if ref.tier == ARCHIVE:
                target = ref
                break
            src = self.local_dir / ref.id
            self.archive_dir.mkdir(parents=True, exist_ok=True)
            if src.exists():
                shutil.move(str(src), str(self.archive_dir / ref.id))
            ref.tier = ARCHIVE
            target = ref
        if target is None:
            raise KeyError(f"artifact {ref_id} 不存在")
        self._rewrite_index(refs)
        return target

    def touch(self, ref_id: str, promote_after: int = 1) -> ArtifactRef:
        """被引用一次：引用计数 +1，达到阈值即升级归档。"""
        refs = self.index()
        target: ArtifactRef | None = None
        for ref in refs:
            if ref.id != ref_id:
                continue
            ref.refs += 1
            target = ref
            break
        if target is None:
            raise KeyError(f"artifact {ref_id} 不存在")
        self._rewrite_index(refs)
        if target.refs >= promote_after and target.tier == LOCAL:
            return self.promote(ref_id)
        return target

    def enforce_policy(self) -> list[str]:
        """把失败/放弃的产出物强制归档。返回被升级的 id。"""
        promoted: list[str] = []
        for ref in self.index():
            if ref.terminal_state in FORCED_ARCHIVE_STATES and ref.tier == LOCAL:
                self.promote(ref.id)
                promoted.append(ref.id)
        return promoted

    def stats(self) -> dict[str, int]:
        refs = self.index()
        return {
            "total": len(refs),
            "local": sum(1 for r in refs if r.tier == LOCAL),
            "archive": sum(1 for r in refs if r.tier == ARCHIVE),
            "forced": sum(1 for r in refs if r.terminal_state in FORCED_ARCHIVE_STATES),
        }


def verify_acceptance(
    contract: TaskContract,
    store: ArtifactStore,
    state: dict[str, Any],
) -> tuple[bool, list[str]]:
    """验收 = 断言通过 ∧ 证据存在 ∧ 证据未被替换。

    只剩断言的话，你只证明了"系统自己认为对了"，人要签字还需要证据。
    """
    problems: list[str] = []
    unmet = contract.unmet(state)
    if unmet:
        problems.append("acceptance unmet: " + describe(unmet))

    by_name = {ref.name: ref for ref in store.index() if ref.task_id == contract.id}
    for name in contract.required_artifacts:
        ref = by_name.get(name)
        if ref is None:
            problems.append(f"缺少证据: {name}")
            continue
        if not store.verify(ref):
            problems.append(f"证据缺失或已被替换: {name}")
    return (not problems), problems


def describe(unmet: dict[str, dict[str, Any]]) -> str:
    return "; ".join(f"{h}: expected {v['expected']!r}, got {v['actual']!r}"
                     for h, v in unmet.items())
