"""产物仓：每个阶段的输入输出都落盘，并记下"谁产的、吃了谁"。

这是四层角色能协作的前提。**上下文不走对话，走磁盘**：

- 执行层被临时拉起时，只读它声明的 `inputs`，不读别人的记忆；
- 拆解层把任务拆成子模块，每个子模块声明自己需要哪些产物；
- 校验层看的是产物 + 声明，而不是"执行者说它做完了"；
- 监管层能从任意产物沿着 `inputs` 往回追到需求原文。

所以每条产物必须自带三样东西：**生产者、输入引用、内容哈希**。
没有这三样，追溯就是口头承诺。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass
class Artifact:
    stage: str
    name: str
    producer: str
    payload: dict[str, Any] = field(default_factory=dict)
    inputs: list[str] = field(default_factory=list)
    at: str = ""
    sha256: str = ""

    @property
    def ref(self) -> str:
        return f"{self.stage}/{self.name}"

    def digest(self) -> str:
        raw = json.dumps(self.payload, ensure_ascii=False, sort_keys=True,
                         default=str).encode()
        return hashlib.sha256(raw).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {"stage": self.stage, "name": self.name, "producer": self.producer,
                "payload": self.payload, "inputs": list(self.inputs),
                "at": self.at, "sha256": self.sha256 or self.digest()}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Artifact":
        return cls(stage=raw["stage"], name=raw["name"],
                   producer=raw.get("producer", ""),
                   payload=raw.get("payload") or {},
                   inputs=list(raw.get("inputs") or []),
                   at=raw.get("at", ""), sha256=raw.get("sha256", ""))


class Workspace:
    """磁盘上的产物仓。一个 stage 一个目录，一条产物一个文件。"""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        (self.root / "artifacts").mkdir(parents=True, exist_ok=True)

    def _path(self, stage: str, name: str) -> Path:
        d = self.root / "artifacts" / stage
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{name}.json"

    def put(self, stage: str, name: str, payload: dict[str, Any], *,
            producer: str, inputs: Iterable[str] = ()) -> Artifact:
        art = Artifact(stage=stage, name=name, producer=producer,
                       payload=payload, inputs=list(inputs),
                       at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        art.sha256 = art.digest()
        self._path(stage, name).write_text(
            json.dumps(art.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return art

    def get(self, ref: str) -> Artifact:
        stage, _, name = ref.partition("/")
        path = self._path(stage, name)
        if not path.exists():
            raise KeyError(f"没有产物 {ref!r}")
        return Artifact.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def refs(self, stage: str | None = None) -> list[str]:
        base = self.root / "artifacts"
        if stage:
            base = base / stage
        if not base.exists():
            return []
        return sorted(f"{p.parent.name}/{p.stem}" for p in base.rglob("*.json"))

    def lineage(self, ref: str) -> list[Artifact]:
        """沿 inputs 往回追，直到需求。用于人工追溯与审计。

        顺序按**依赖深度后序**（祖先在前），不按时间戳——
        同一次运行里产物时间几乎相同，按时间排会得到不稳定顺序。
        """
        order: list[Artifact] = []
        seen: set[str] = set()

        def visit(cur: str) -> None:
            if cur in seen:
                return
            seen.add(cur)
            art = self.get(cur)
            for parent in art.inputs:
                visit(parent)
            order.append(art)

        visit(ref)
        return order

    def describe(self) -> str:
        stages: dict[str, int] = {}
        for ref in self.refs():
            stages[ref.split("/")[0]] = stages.get(ref.split("/")[0], 0) + 1
        return "，".join(f"{k} {v}" for k, v in sorted(stages.items())) or "空"
