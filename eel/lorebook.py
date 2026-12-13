"""设定集：记录"物"的特性与认知。

## 和记忆的区别

| | 记忆 | 设定集 |
|---|---|---|
| 形态 | 一条条事实（key → value） | 一个**对象**的完整档案 |
| 更新 | 追加/覆盖单条 | 改属性、补认知，保留演变 |
| 用途 | 检索"用户说过什么" | 回答"这个东西是什么、怎么运作、我知道到哪一步" |

记忆回答"谁说了什么"，设定集回答"**这个世界是怎么运作的**"。

## 为什么单开一层

LLM 的权重里没有"我们这群人的具体世界"：谁是主人、夜航是什么、
一箱奶是什么牌子的。这些只能靠外部结构喂给它。设定集就是那个结构：
**结构化、可读、可改，并且能被人审阅**——而不是散在几十条记忆里靠检索拼。

## 条目结构

```json
{"id": "lore-…", "kind": "person|thing|place|concept",
 "key": "2651208410", "name": "菲尔摩杰格", "aliases": ["天火魔龙", "主人"],
 "attributes": {"角色": "群主", "偏好": "简短回答"},
 "cognition": "他做 EEL 项目，喜欢刨根问底；不确定的事会追问。",
 "confidence": 0.8, "sources": ["group-263735866"], "updated_at": "…"}
```

`cognition` 是**当前理解**，不是事实清单——这是它和记忆最大的区别：
记忆存"他说项目叫夜航"，设定集存"夜航是他的 Rust 项目，他在意可回退"。

## 注入

每轮按"用户提到谁/什么"挑相关条目，渲染成紧凑的 `[设定]` 块。
上限由 `max_entries` 控制——设定集不该把上下文吃光。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KINDS = ("person", "thing", "place", "concept")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _ident(key: str) -> str:
    return "lore-" + hashlib.sha256(key.encode()).hexdigest()[:12]


@dataclass
class Entry:
    id: str
    kind: str
    key: str                       # QQ 号 / 规范名
    name: str
    aliases: list[str] = field(default_factory=list)
    attributes: dict[str, str] = field(default_factory=dict)
    cognition: str = ""
    confidence: float = 0.6
    sources: list[str] = field(default_factory=list)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "key": self.key,
                "name": self.name, "aliases": list(self.aliases),
                "attributes": dict(self.attributes),
                "cognition": self.cognition,
                "confidence": round(self.confidence, 2),
                "sources": list(self.sources),
                "updated_at": self.updated_at}

    def render(self) -> str:
        head = f"- {self.name}"
        if self.aliases:
            head += f"（别名：{'、'.join(self.aliases[:4])}）"
        head += f" [{self.kind}]"
        lines = [head]
        if self.attributes:
            pairs = "；".join(f"{k}={v}" for k, v in list(
                self.attributes.items())[:6])
            lines.append(f"    属性：{pairs}")
        if self.cognition:
            lines.append(f"    认知：{self.cognition[:200]}")
        lines.append(f"    （置信 {self.confidence}）")
        return "\n".join(lines)

    def matches(self, text: str) -> bool:
        if not text:
            return False
        if self.name and self.name in text:
            return True
        if self.key and len(self.key) >= 4 and self.key in text:
            return True
        return any(alias and alias in text for alias in self.aliases)


@dataclass
class Lorebook:
    path: Path
    scope: str = ""
    max_entries: int = 3
    max_tokens_hint: int = 700      # 只做提示，不做硬截断

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    # ---- 存取 ----
    def all(self) -> list[Entry]:
        if not self.path.exists():
            return []
        folded: dict[str, Entry] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            entry = Entry(
                id=str(raw.get("id") or ""), kind=str(raw.get("kind") or "thing"),
                key=str(raw.get("key") or ""), name=str(raw.get("name") or ""),
                aliases=list(raw.get("aliases") or []),
                attributes=dict(raw.get("attributes") or {}),
                cognition=str(raw.get("cognition") or ""),
                confidence=float(raw.get("confidence") or 0.6),
                sources=list(raw.get("sources") or []),
                updated_at=str(raw.get("updated_at") or ""))
            folded[entry.id] = entry       # 同 id 后写胜出
        return list(folded.values())

    def get(self, key: str) -> Entry | None:
        for entry in self.all():
            if entry.key == key or entry.name == key:
                return entry
        return None

    def upsert(self, kind: str, key: str, name: str = "",
               aliases: list[str] | None = None,
               attributes: dict[str, str] | None = None,
               cognition: str = "", confidence: float | None = None,
               source: str = "") -> Entry:
        if kind not in KINDS:
            raise ValueError(f"kind 非法：{kind}（允许 {KINDS}）")
        if not key.strip():
            raise ValueError("key 不能为空")
        ident = _ident(key)
        existing = next((e for e in self.all() if e.id == ident), None)
        entry = existing or Entry(id=ident, kind=kind, key=key, name=name or key)
        entry.kind = kind
        entry.key = key
        if name:
            entry.name = name
        if aliases:
            merged = list(dict.fromkeys([*entry.aliases, *aliases]))
            entry.aliases = merged[:12]
        if attributes:
            entry.attributes.update({k: str(v) for k, v in attributes.items()})
        if cognition:
            entry.cognition = cognition[:500]
        if confidence is not None:
            entry.confidence = max(0.0, min(1.0, float(confidence)))
        if source and source not in entry.sources:
            entry.sources.append(source)
        entry.updated_at = _now()

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        return entry

    # ---- 注入 ----
    def relevant(self, text: str, limit: int | None = None) -> list[Entry]:
        limit = limit or self.max_entries
        hits = [e for e in self.all() if e.matches(text)]
        hits.sort(key=lambda e: (-e.confidence, e.updated_at), reverse=False)
        return hits[:limit]

    def render_block(self, text: str, limit: int | None = None) -> str:
        entries = self.relevant(text, limit)
        if not entries:
            return ""
        lines = ["[设定]（长期认知，不是本轮对话内容）"]
        lines += [entry.render() for entry in entries]
        return "\n".join(lines)
