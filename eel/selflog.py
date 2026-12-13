"""自己的活动记录：让它有"我做过什么"，而不只是"用户问过什么"。

## 为什么需要

自画像之前只能复述用户的话，因为记忆里全是"你问我答"。
它说「我没什么自己关注的」——是诚实的，因为确实没有。

这一层把它**自己的行为**写进记忆：

| 动作 | 记成 |
|---|---|
| 主动开口 | `self/initiated`：说了什么、由什么触发 |
| 拒绝请求 | `self/refused`：拒了什么、哪一类 |
| 追问 | `self/asked`：问了什么 |
| 自主探索 | `self/explored`：查了什么、学到几条 |

这些是**它自己发起的**，不是被要求的。自画像有这些材料，
才可能说出"我最近在琢磨什么"。
"""

from __future__ import annotations

import json
import time
from typing import Any

KIND = "entity"
PREFIX = "self/"


def record(memory: Any, action: str, detail: str,
           scope: str = "self", confidence: float = 0.7) -> bool:
    """记一条自己的活动。失败不抛（活动记录不该打断主流程）。"""
    if memory is None or not (detail or "").strip():
        return False
    # 每条活动一个独立 key：同 key 会被 MemoryStore 的"同键覆盖"吃掉，
    # 次数就丢了（实测：两次主动发言只剩一条）。
    # 毫秒级后缀仍会撞（同一毫秒内连写两次），所以再加随机段。
    import uuid

    stamp = time.strftime("%H%M%S")
    key = f"{PREFIX}{action}/{stamp}-{uuid.uuid4().hex[:6]}"
    record_dict = {
        "kind": KIND,
        "key": key,
        "name": f"我的{_label(action)}",
        "value": f"{time.strftime('%m-%d %H:%M')} {detail[:200]}",
        "confidence": confidence,
        "aliases": [],
    }
    try:
        # force=True：活动记录必须逐条保留。默认的值相似去重会把
        # "我拒绝了关机"和"我拒绝了格式化"并成一条，次数就丢了。
        try:
            memory.add(record_dict, scope, source="selflog", force=True)
        except TypeError:
            memory.add(record_dict, scope, source="selflog")
        return True
    except Exception:
        return False


def _label(action: str) -> str:
    return {"initiated": "主动发言", "refused": "拒绝", "asked": "追问",
            "explored": "探索"}.get(action, action)


def recent(memory: Any, scope: str = "self", limit: int = 10) -> list[dict]:
    """取最近的活动记录（给自画像当材料）。"""
    if memory is None:
        return []
    try:
        items = [m.to_dict() for m in memory.active(scope)]
    except Exception:
        return []
    own = [item for item in items
           if str(item.get("key") or "").startswith(PREFIX)]
    own.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return own[:limit]


def summary(memory: Any, scope: str = "self") -> str:
    """一句话概括最近的自主行为，给自画像当输入。"""
    items = recent(memory, scope, limit=20)
    if not items:
        return ""
    counts: dict[str, int] = {}
    for item in items:
        parts = str(item.get("key") or "").split("/")
        action = parts[1] if len(parts) > 1 else "unknown"
        counts[action] = counts.get(action, 0) + 1
    parts = [f"{_label(action)} {count} 次" for action, count in counts.items()]
    lines = ["最近我自己的动作：" + "、".join(parts)]
    for item in items[:4]:
        lines.append(f"- {str(item.get('value'))[:80]}")
    return "\n".join(lines)
