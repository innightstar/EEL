"""群聊门控：先判断"要不要回应"，再决定"要不要思考"。

## 为什么值得单独做一层

群聊里大部分消息不是对 bot 说的。直接进主循环要付：L0 设定 + 记忆注入 +
工具集 + 对抗裁判（+1 次调用）+ 可能的重写。这些成本在"这条根本不用回"的
消息上全是浪费。

## 两级触发

| 级别 | 触发 | 代价 | 准确度 |
|---|---|---|---|
| **点名** | `@bot`（含 CQ 码） | 0 次调用 | 精确，不会漏 |
| **语义** | 一次便宜的分类调用 | 1 次小调用 | 会错，所以要有兜底 |

点名优先：被 @ 就一定回，不再问分类器。
私聊不走门控（私聊默认就是要找它）。

## 分类器说什么

只回答一个问题：**这条消息需要这个 bot 回应吗？**

```
{"respond": true/false, "reason": "一句话"}
```

宁可少回，也不要抢话：群聊里"抢话"比"没接话"更烦人。
所以默认是 **不回**：解析失败、调用失败、超时，一律不回（但记日志）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

PROMPT = """你在判断：群里这条消息，需不需要一个叫「{name}」的助手回应。

最近的对话（可能为空）：
{context}

新消息（发送者 {sender}）：
{message}

只回答一个问题：这条消息是在对助手说话、或者明确需要助手来回答/帮忙吗？

需要回应的情况：
- 直接提问（技术问题、求助、询问信息）
- 明确招呼助手（"在吗"、"帮我看看这个"）
- 提到只有助手能做的事（工具、查资料、写代码）
- 话题明确指向助手（承接助手上一轮的发言）

不需要回应的情况：
- 用户之间闲聊、寒暄、打招呼
- 情绪表达、吐槽、感叹
- 已经在和别的成员对话
- 只是重复或附和别人的话

只输出 JSON：
{{"respond": true 或 false, "reason": "一句话说明"}}"""


@dataclass
class Decision:
    respond: bool
    trigger: str = ""        # mention | semantic | private | forced | fallback
    reason: str = ""
    skipped_cost: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"respond": self.respond, "trigger": self.trigger,
                "reason": self.reason, "skipped_cost": self.skipped_cost}


def _at_me(segments: list[dict[str, Any]] | None, self_id: Any,
           text: str = "") -> bool:
    """被点名了吗？消息段里的 at，或退化到 CQ 码文本。"""
    target = str(self_id or "")
    for segment in segments or []:
        if segment.get("type") != "at":
            continue
        data = segment.get("data") or {}
        qq = str(data.get("qq") or "")
        if qq and (qq == target or qq == "all" and target):
            return True
    if target:
        if f"[CQ:at,qq={target}]" in (text or ""):
            return True
    return False


def _parse(raw: str) -> tuple[bool, str]:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return False, "分类器输出不是 JSON"
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return False, "分类器输出不是合法 JSON"
    return bool(data.get("respond")), str(data.get("reason") or "")[:120]


@dataclass
class Gate:
    """群聊门控。`mode` 决定严格程度。

    - `off`      ：都回（调试用）
    - `mention`  ：只回被点名的
    - `semantic` ：点名直接回，其余问分类器
    """

    mode: str = "semantic"
    call: Callable[[str], str] | None = None
    bot_name: str = "助手"
    context_lines: int = 3
    history: list[str] | None = None

    def __post_init__(self) -> None:
        if self.history is None:
            self.history = []

    def remember(self, line: str) -> None:
        self.history.append(line)
        if len(self.history) > 20:
            del self.history[:-20]

    def decide(self, incoming: Any) -> Decision:
        if self.mode == "off":
            return Decision(True, "forced", "门控关闭")

        if _at_me(getattr(incoming, "segments", None),
                  getattr(incoming, "self_id", 0),
                  getattr(incoming, "text", "")):
            return Decision(True, "mention", "被点名")

        if self.mode == "mention":
            return Decision(False, "semantic", "未点名")

        if self.call is None:
            # 没配分类器却想语义判断：退回"不回"，别偷偷全回
            return Decision(False, "fallback", "未配置分类器")

        context = "\n".join(self.history[-self.context_lines:]) or "（无）"
        prompt = PROMPT.format(name=self.bot_name, context=context,
                              sender=getattr(incoming, "sender_name", "") or
                              str(getattr(incoming, "user_id", "")),
                              message=(getattr(incoming, "text", "") or "")[:500])
        try:
            raw = self.call(prompt)
        except Exception as exc:
            return Decision(False, "fallback", f"分类器异常：{exc}")
        respond, reason = _parse(raw)
        return Decision(respond, "semantic", reason)
