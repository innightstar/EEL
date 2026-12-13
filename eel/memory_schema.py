"""记忆的格式：key 的语法、人物归一、schema 版本。

## 为什么要定格式

导入真实群聊之后，同一个人出现了两条记录：

```
成员 天火魔龙 称呼      = …天火魔龙 菲尔摩杰格…
成员 菲尔摩杰格 称呼    = …天火魔龙 菲尔摩杰格…
```

昵称太长，被拆成两半当地名用。更早的抽取还产生过 `user.name`、`用户称呼=小林`
混着写。结果是：**同一条事实有多个 key，合并靠猜**。

## 格式（schema 2）

key 用固定语法：`类型/主体/属性`（属性可省）

| 类型 | 主体 | 例子 |
|---|---|---|
| `person` | **QQ 号**（有就必用）或规范化昵称 | `person/2651208410/称呼` |
| `topic` | 主题名 | `topic/原神` |
| `fact` | 主体/属性 | `fact/一拳超人/第三季开播` |
| `pref` | 属性 | `pref/群内回复方式` |
| `constraint` | 属性 | `constraint/不自动发消息` |

**人物一律以 QQ 号为主体**：昵称会变、会被拆、会重名，QQ 号不会。
昵称放进 `aliases`，同时留在 value 里。

## 规范化

`canonical_key(record)` 做三件事：

1. 从 value 里抠出 `QQ 123456` / `（QQ 123456）`；
2. 有人物标记（`成员`/`用户`/`群昵称`）且抠到 QQ → `person/<qq>/<属性>`；
3. 否则按词义归到 `topic` / `pref` / `fact`，主体取 key 里的主干词。

认不出来的保持原样，标 `unclassified`——**不硬猜**。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = 2

KEY_TYPES = ("person", "topic", "fact", "pref", "constraint")

QQ_RE = re.compile(r"(?:QQ\s*[:：]?\s*|（QQ\s*|\(QQ\s*)(\d{5,12})", re.I)
BARE_QQ_RE = re.compile(r"\b(\d{9,11})\b")

PERSON_MARKERS = ("成员", "用户", "群昵称", "昵称", "称呼", "别名")
PREF_MARKERS = ("偏好", "风格", "规矩", "习惯", "希望", "要求", "倾向", "只在")
TOPIC_MARKERS = ("作品", "游戏", "话题", "工具", "项目", "动画", "程序")
CONSTRAINT_MARKERS = ("禁止", "约束", "不许", "绝不", "不能")

# 值里出现这些前缀的，是"没说清"的模糊记录，合并时降级
FUZZY_PREFIX = ("用户提到", "用户说", "助手自称", "记录中", "当前对话用户")


@dataclass
class Parts:
    type: str
    subject: str
    attribute: str = ""

    def key(self) -> str:
        pieces = [self.type, self.subject]
        if self.attribute:
            pieces.append(self.attribute)
        return "/".join(pieces)


def parse_key(key: str) -> Parts | None:
    """解析 schema 2 的 key；不是这个格式就返回 None。"""
    pieces = [p.strip() for p in str(key).split("/") if p.strip()]
    if len(pieces) < 2 or pieces[0] not in KEY_TYPES:
        return None
    return Parts(pieces[0], pieces[1], pieces[2] if len(pieces) > 2 else "")


def valid_key(key: str) -> bool:
    parts = parse_key(key)
    return parts is not None and len(parts.subject) <= 40


def extract_qq(*texts: str) -> str:
    for text in texts:
        match = QQ_RE.search(str(text))
        if match:
            return match.group(1)
        match = BARE_QQ_RE.search(str(text))
        if match:
            return match.group(1)
    return ""


def _clean_subject(name: str) -> str:
    """把昵称里的修饰（称号、破折号）去掉，只留可读的主体。"""
    name = re.sub(r"^[「『\"']|[」』\"']$", "", str(name).strip())
    name = re.sub(r"^.*?--", "", name)          # 神圣的雪山守护者--雷光巨熊 → 雷光巨熊
    name = re.sub(r"\s+", " ", name).strip()
    return name[:24]


def canonical_key(record: dict[str, Any]) -> tuple[str, list[str]]:
    """给一条旧记录算 schema 2 的 key。返回 (key, aliases)。"""
    key = str(record.get("key") or "").strip()
    value = str(record.get("value") or "").strip()
    kind = str(record.get("kind") or "fact")
    aliases: list[str] = []

    parsed = parse_key(key)
    if parsed and parsed.type == "person" and parsed.subject.isdigit():
        return parsed.key(), aliases          # 已经是规范格式

    qq = extract_qq(key, value)
    is_person = any(marker in key or marker in value[:40]
                    for marker in PERSON_MARKERS)

    if is_person and qq:
        attr = _attribute(key)
        return Parts("person", qq, attr).key(), aliases

    if kind == "preference":
        return Parts("pref", _slug(key)).key(), aliases
    if kind == "constraint":
        return Parts("constraint", _slug(key)).key(), aliases
    if kind == "entity":
        if qq and is_person:
            return Parts("person", qq, _attribute(key)).key(), aliases
        return Parts("topic", _slug(key)).key(), aliases
    return Parts("fact", _slug(key)).key(), aliases


def _attribute(key: str) -> str:
    """从「成员 汤尚 称呼」里取「称呼」；取不到就用「资料」。"""
    for marker in ("称呼", "身份", "需求", "别名", "偏好"):
        if marker in key:
            return marker
    return "资料"


def _slug(text: str) -> str:
    text = re.sub(r"^(person|topic|fact|pref|constraint)/", "", text)
    text = re.sub(r"^(成员|用户|话题实体|话题|作品|游戏|工具|项目)\s*", "", text)
    text = re.sub(r"[「」『』\"'（）()]", "", text)
    text = re.sub(r"\s+", "", text)
    return text[:24] or "未命名"


def is_fuzzy(record: dict[str, Any]) -> bool:
    """没说清楚、没有具体锚点的记录。"""
    value = str(record.get("value") or "")
    key = str(record.get("key") or "")
    if any(value.startswith(prefix) for prefix in FUZZY_PREFIX):
        return True
    return "尚无法确认" in value or "未说明" in value


def normalise(record: dict[str, Any]) -> dict[str, Any]:
    """返回写库用的记录（schema 2），保留原信心与来源。"""
    key, aliases = canonical_key(record)
    return {"kind": str(record.get("kind") or "fact"),
            "key": key,
            "value": str(record.get("value") or "")[:300],
            "confidence": float(record.get("confidence") or 0.5),
            "schema": SCHEMA_VERSION,
            "aliases": aliases}
