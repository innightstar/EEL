"""git 资产仓：唯一事实源。

原则（§3.1）：
- 权威源是 git 里的资产 JSON；图只是投影，可丢弃、可重建。
- 必须能按 commit 快照 —— 否则历史评估不可复现，反事实重放没有数据基础。
- 引用完整性做成提交时门禁（图腐化是静默的）。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Iterable

from .graph import integrity_report
from .model import Asset, AssetSet


class GitUnavailable(RuntimeError):
    pass


class AssetStore:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.nodes_dir = self.root / "assets" / "nodes"
        self.knowledge_dir = self.root / "assets" / "knowledge"

    # ---- 读写 ----

    def load(self) -> AssetSet:
        if not self.nodes_dir.exists():
            self.nodes_dir.mkdir(parents=True, exist_ok=True)
        return AssetSet.load(self.nodes_dir)

    def save(self, asset: Asset) -> Path:
        self.nodes_dir.mkdir(parents=True, exist_ok=True)
        path = self.nodes_dir / f"{asset.id}.json"
        path.write_text(
            json.dumps(asset.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    # ---- 泛用知识库（蒸馏产物）----

    def load_knowledge(self) -> list[Asset]:
        if not self.knowledge_dir.exists():
            return []
        out: list[Asset] = []
        for path in sorted(self.knowledge_dir.glob("*.json")):
            out.append(Asset.from_dict(json.loads(path.read_text(encoding="utf-8"))))
        return out

    def knowledge_derived_from(self) -> dict[str, str]:
        """已经蒸馏过的来源 → 知识 id。用于去重：同一条资产不重复沉淀。"""
        out: dict[str, str] = {}
        for asset in self.load_knowledge():
            src = asset.origin.get("derived_from")
            if src:
                out[src] = asset.id
        return out

    def save_knowledge(self, asset: Asset) -> Path:
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        path = self.knowledge_dir / f"{asset.id}.json"
        path.write_text(
            json.dumps(asset.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def save_all(self, assets: Iterable[Asset]) -> None:
        for asset in assets:
            self.save(asset)

    # ---- git ----

    def _git(self, *args: str, check: bool = True) -> str:
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError as exc:  # pragma: no cover
            raise GitUnavailable("git not found on PATH") from exc
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}"
            )
        return proc.stdout.strip()

    def is_repo(self) -> bool:
        """只有当 root 自己就是仓库顶层时才算。否则 git 会向上找到父仓库，
        把提交写到别处去（这个坑很隐蔽）。"""
        try:
            top = self._git("rev-parse", "--show-toplevel")
        except Exception:
            return False
        try:
            return Path(top).resolve() == self.root
        except OSError:
            return False

    def init(self) -> None:
        if not self.is_repo():
            self._git("init", "-q")
        self._git("config", "user.name", "EEL Replica")
        self._git("config", "user.email", "eel@local")

    def commit(self, message: str) -> str:
        self._git("add", "-A")
        staged = self._git("diff", "--cached", "--name-only")
        if not staged:
            return self.head()  # 无变更，幂等
        self._git("commit", "-q", "-m", message)
        return self.head()

    def head(self) -> str:
        try:
            return self._git("rev-parse", "HEAD")
        except Exception:
            return "dev"

    def status_porcelain(self) -> list[str]:
        out = self._git("status", "--porcelain")
        return [line for line in out.splitlines() if line.strip()]

    # ---- 按 commit 快照 ----

    def load_at(self, ref: str) -> AssetSet:
        """重建某个 commit 的资产集。

        反事实重放需要"当时的资产树"；只剩实时 DB 就没有这个能力。
        """
        listing = self._git("ls-tree", "-r", "--name-only", ref, "--", "assets/nodes")
        assets: dict[str, Asset] = {}
        for line in listing.splitlines():
            path = line.strip()
            if not path.endswith(".json"):
                continue
            raw = self._git("show", f"{ref}:{path}")
            asset = Asset.from_dict(json.loads(raw))
            assets[asset.id] = asset
        roots = sorted(a.id for a in assets.values() if a.kind.value == "route")
        return AssetSet(assets=assets, roots=roots)

    # ---- 门禁 ----

    def integrity(self) -> list[str]:
        return integrity_report(self.load())

    def gate(self) -> None:
        """提交前门禁：引用完整性 + 效应句柄声明。"""
        problems = self.integrity()
        if problems:
            raise RuntimeError("integrity gate failed:\n  - " + "\n  - ".join(problems))

    def asset_commit_fingerprint(self) -> str:
        """写进 trace 的 asset_set_commit。"""
        return self.head()[:12]
