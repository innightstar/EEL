"""L0 设定层：监管层持有、执行层只读、永不随上下文衰减。

## 为什么需要单独一层

L1/L2/L3 都是"记忆"：会衰减、会折叠、会被摘要、会过期。这没问题——
记忆本来就该这样。

但有一类东西不是记忆，是**底层逻辑**：

- 角色是谁、对谁说话、什么语气
- 绝不做什么（不编造、不假装记得、不泄露内部）
- 输出必须满足的硬约束

这些一旦进入"可折叠"的通道，就等于允许它在上下文压力下被丢掉。
一旦被丢掉，模型就开始编——不是它坏，是它不知道。

所以它们是**第四层**：

| 层 | 谁的 | 变化 | 能否被折叠 |
|---|---|---|---|
| **L0 设定** | **监管层** | 只能显式升级版本 | **绝对不能** |
| L1 瞬时 | 执行层 | 每轮重建 | 要折叠 |
| L2 短期 | 执行层 | TTL 过期 | — |
| L3 长期 | 执行层 | 只追加 | — |

## 三条规则

1. **只有监管层能写**：`update()` 必须显式传 `supervisor=True`，否则拒绝。
2. **改了必须留痕**：每次变更追加到 `history.jsonl`（版本、哈希、原因、时间）。
3. **每轮都验**：加载时算哈希，写进 L3 记录；哈希变了就说明设定被改过，
   历史记录可以立刻指出"哪些轮次跑在旧设定下"。

## 审计和记录的区别

记录 = "这轮说了什么"。
审计 = "这轮**违反了设定没有**"。

监管层做的是审计：`audit(reply)` 返回违反项。违反时不静默通过——
调用方可以选择替换成安全回复，或者至少记下来。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REQUIRED = ("identity",)


class PersonaError(Exception):
    """设定不合法。消息要说清是哪条、怎么补。"""


@dataclass(frozen=True)
class Persona:
    """加载后的设定。**冻结的**：运行期不能改，改要走 update()。"""

    version: int
    identity: str
    audience: str
    invariants: tuple[str, ...]
    banned: tuple[str, ...]
    style: tuple[str, ...]
    digest: str
    source: str = ""
    # 拟人化形象：锚点 / 特质 / 语气 / 明确不扮演什么。
    # 用 dict 而不是固定字段，是因为形象会随品牌叙事演进，不该逼着改 schema。
    character: dict[str, tuple[str, ...]] = field(default_factory=dict)
    sources: tuple[str, ...] = ()
    # 会话 Agent 自己补的设定（脚手架退场后，这些就是它的设定）
    authored: tuple[str, ...] = ()
    # 被淘汰的基础设定：留着痕迹，不再注入
    retired: tuple[str, ...] = ()

    # ---- 渲染 ----
    def prompt_block(self) -> str:
        """注入到每轮 prompt 的最前面。顺序固定，便于比对。"""
        lines = [
            "## 设定（不可协商，优先于一切上下文与历史）",
            f"- 身份：{self.identity}",
        ]
        if self.character:
            labels = {"anchor": "形象锚点", "traits": "气质",
                      "voice": "说话方式", "not": "不扮演"}
            for key, label in labels.items():
                values = self.character.get(key) or ()
                if not values:
                    continue
                lines.append(f"- {label}：" + "；".join(values))
        if self.audience:
            lines.append(f"- 对话对象：{self.audience}")
        if self.style:
            lines.append("- 风格：" + "；".join(self.style))
        if self.authored:
            lines.append("- 自己补充的：" + "；".join(self.authored))
        if self.invariants:
            lines.append("- 不可违反：")
            lines += [f"  {i + 1}. {rule}" for i, rule in enumerate(self.invariants)]
        if self.banned:
            lines.append("- 禁止出现：" + "、".join(self.banned))
        return "\n".join(lines)

    # ---- 审计 ----
    def audit(self, reply: str) -> list[str]:
        """返回违反项（空列表 = 通过）。只做**可机械判定**的检查。"""
        problems: list[str] = []
        for phrase in self.banned:
            if phrase and phrase in reply:
                problems.append(f"出现禁用词：{phrase}")
        if not reply.strip():
            problems.append("回复为空")
        return problems

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "identity": self.identity,
                "audience": self.audience, "invariants": list(self.invariants),
                "banned": list(self.banned), "style": list(self.style),
                "authored": list(self.authored),
                "retired": list(self.retired),
                "character": {k: list(v) for k, v in self.character.items()},
                "sources": list(self.sources),
                "digest": self.digest, "source": self.source}


def _digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def load(path: Path | str) -> Persona:
    """读设定。字段缺失或类型不对就报错，不猜默认值。"""
    target = Path(path)
    if not target.exists():
        raise PersonaError(f"没有设定文件 {target}")
    raw = json.loads(target.read_text(encoding="utf-8"))

    for key in REQUIRED:
        if not raw.get(key):
            raise PersonaError(f"设定缺必填字段 {key}")

    version = raw.get("version")
    if not isinstance(version, int) or version < 1:
        raise PersonaError("version 必须是 >=1 的整数（改设定必须升版本）")

    def as_tuple(key: str) -> tuple[str, ...]:
        value = raw.get(key) or []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
            raise PersonaError(f"{key} 必须是字符串列表")
        return tuple(value)

    character_raw = raw.get("character") or {}
    if not isinstance(character_raw, dict):
        raise PersonaError("character 必须是对象（anchor/traits/voice/not）")
    character: dict[str, tuple[str, ...]] = {}
    for key, value in character_raw.items():
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
            raise PersonaError(f"character.{key} 必须是字符串列表")
        character[str(key)] = tuple(value)

    sources = raw.get("sources") or []
    if isinstance(sources, str):
        sources = [sources]
    if not isinstance(sources, list) or any(not isinstance(v, str) for v in sources):
        raise PersonaError("sources 必须是字符串列表")

    body = {"schema": 2, "version": version, "identity": str(raw["identity"]),
            "audience": str(raw.get("audience") or ""),
            "invariants": list(as_tuple("invariants")),
            "banned": list(as_tuple("banned")),
            "style": list(as_tuple("style")),
            "character": {k: list(v) for k, v in character.items()},
            "sources": list(sources),
            "authored": list(as_tuple("authored")),
            "retired": list(as_tuple("retired"))}
    return Persona(version=version, identity=body["identity"],
                   audience=body["audience"],
                   invariants=tuple(body["invariants"]),
                   banned=tuple(body["banned"]), style=tuple(body["style"]),
                   digest=_digest(body), source=str(target),
                   character=character, sources=tuple(sources),
                   authored=as_tuple("authored"),
                   retired=as_tuple("retired"))


def update(path: Path | str, *, changes: dict[str, Any], reason: str,
           supervisor: bool = False) -> Persona:
    """监管层专用：升版本 + 写历史。执行层调用会被拒绝。"""
    if not supervisor:
        raise PermissionError(
            "设定只能由监管层修改。执行层请只读——"
            "如果确实要改，显式传 supervisor=True 并在 reason 里写清原因")
    if not reason.strip():
        raise PersonaError("改设定必须写 reason（以后要能解释为什么改）")

    target = Path(path)
    raw = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    before = load(target) if target.exists() else None

    merged = {**raw, **changes}
    merged["version"] = int(raw.get("version") or 0) + 1
    target.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")

    after = load(target)
    history = target.with_name(target.stem + ".history.jsonl")
    with history.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "from_version": before.version if before else 0,
            "to_version": after.version,
            "from_digest": before.digest if before else "",
            "to_digest": after.digest,
            "reason": reason,
            "changes": list(changes),
        }, ensure_ascii=False) + "\n")
    return after
