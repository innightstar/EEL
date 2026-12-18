"""群聊参与判定：先判"回不回"，回了才选"以什么身份、什么角度"。

## 两个阶段，不能合并

第一问：**这条要不要接？** —— 答案只有"接"或"不接"。
第二问（仅当接）：**以什么身份接？** —— 回答者 / 补充者 / 纠正者 / 追问者 / 陪聊。

把"不接"写成"旁观"是错的：旁观是一种参与姿态（看着、不发言），
和"这条我不该开口"不是一回事。混在一起会让日志和统计失真，
也让"今天它插了多少次话"无法回答。

## 放宽的方向

放宽的是**第一问的阈值**：非 @ 消息也可以接，只要它能提供信息或情绪价值。
收紧的仍然是这三条：

1. 别人两人正在互相接话 → 不接
2. 情绪内容（吐槽/坏消息/骂人）→ 只陪聊，不给建议
3. 没有依据 → 不许选"纠正"
"""

from __future__ import annotations

import json
from pathlib import Path

import json
from dataclasses import dataclass
from typing import Any, Callable

ROLES = ("answer", "supplement", "correct", "ask", "banter")

ROLE_LABEL = {
    "answer": "回答者",
    "supplement": "补充者",
    "correct": "纠正者",
    "ask": "追问者",
    "banter": "陪聊",
}

PROMPT = """群里有人发了消息。分两步判断。

**第一步：这条要不要接？**
接（respond=true）的情况：有人提问、有讨论你能补充、有人说错了你有依据、
你想追问关键细节、或者纯粹适合接一句闲聊。
不接（respond=false）的情况：别人两人正在互相接话、话题完全插不上、
没有依据的纠正、你只会重复别人说过的话。

**第二步：如果接，以什么身份？**（不接就留空）
- answer     回答者：有人明确提问，你直接回答
- supplement 补充者：他们在讨论你了解的事，补充一个点
- correct    纠正者：有人说错了且你有依据（没依据就别选）
- ask        追问者：追问一个关键细节，以便更准确
- banter     陪聊：纯闲聊，接一句，不需要信息量

再给一个**参与角度**：一句话说明从哪个角度介入。

最近的对话（可能为空）：
{context}

新消息（{sender}）：
{message}

输出严格 JSON：
{{"respond": true 或 false,
  "role": "接的时候填上面五个之一，不接留空",
  "angle": "接的时候一句话说明角度，不接留空",
  "confidence": 0到1,
  "reason": "为什么接/不接"}}
"""


@dataclass
class Decision:
    respond: bool
    trigger: str = ""        # mention | semantic | private | forced | fallback
    reason: str = ""
    role: str = ""           # 只有 respond=True 时才有意义
    angle: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"respond": self.respond, "trigger": self.trigger,
                "reason": self.reason, "role": self.role,
                "angle": self.angle, "confidence": round(self.confidence, 2)}

    def render_angle(self) -> str:
        """回的时候才注入：用身份和角度取代"你该不该回"。"""
        if not self.respond:
            return ""
        label = ROLE_LABEL.get(self.role, "补充者")
        parts = [f"[参与] 身份：{label}"]
        if self.angle:
            parts.append(f"角度：{self.angle}")
        if self.role == "correct":
            parts.append("纠正必须给依据；没有依据就改成补充。")
        if self.role == "banter":
            parts.append("这轮不需要信息量，别硬讲道理。")
        return "；".join(parts)


def parse(raw: str) -> dict[str, Any]:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {"respond": False, "role": "", "angle": "", "confidence": 0.0,
                "reason": "判定输出不是 JSON"}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {"respond": False, "role": "", "angle": "", "confidence": 0.0,
                "reason": "判定输出不是合法 JSON"}

    respond = data.get("respond")
    if isinstance(respond, str):
        respond = respond.strip().lower() in ("true", "yes", "1")
    role = str(data.get("role") or "").strip().lower()
    if role not in ROLES:
        role = "" if not respond else "supplement"
    try:
        confidence = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return {"respond": bool(respond), "role": role,
            "angle": str(data.get("angle") or "")[:120],
            "confidence": max(0.0, min(1.0, confidence)),
            "reason": str(data.get("reason") or "")[:160]}


def _at_me(segments: list[dict[str, Any]] | None, self_id: Any,
           text: str = "") -> bool:
    target = str(self_id or "")
    for segment in segments or []:
        if segment.get("type") != "at":
            continue
        qq = str((segment.get("data") or {}).get("qq") or "")
        if qq and (qq == target or qq == "all"):
            return True
    return bool(target) and f"[CQ:at,qq={target}]" in (text or "")


@dataclass
class Gate:
    mode: str = "semantic"
    call: Callable[[str], str] | None = None
    bot_name: str = "助手"
    context_lines: int = 4
    min_confidence: float = 0.45
    history: list[str] = None
    history_path: Any = None       # 落盘路径：进程结束/重启后还能接着上文

    def __post_init__(self) -> None:
        if self.history is None:
            self.history = []
        if self.history_path:
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(Path(self.history_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return
        if isinstance(data, list):
            self.history = [str(item) for item in data][-100:]

    def save(self) -> None:
        """把最近上下文写到磁盘。失败不影响主流程（上下文是缓存，不是真相）。"""
        if not self.history_path:
            return
        try:
            target = Path(self.history_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(self.history[-100:], ensure_ascii=False, indent=0),
                encoding="utf-8")
        except OSError:
            pass

    def remember(self, line: str) -> None:
        self.history.append(line)
        if len(self.history) > 100:
            del self.history[:-100]
        # 写穿：系统关机/进程被杀时不可能保证走到 atexit
        self.save()

    def recent_context(self, limit: int = 12,
                       exclude_last: bool = True) -> list[str]:
        """最近的群聊记录（默认不含刚收到的这条——它会单独出现在本轮消息里）。"""
        lines = self.history[:-1] if exclude_last and self.history else self.history
        return list(lines[-limit:])

    def _two_others_talking(self) -> bool:
        """最近两条是**两个不同的人**在互相接话吗？是就别插。

        注意是"不同的人"：同一个人连发两条不算对话（可能只是补充），
        而甲→乙→甲这种来回才是"两个人正在聊"。
        """
        recent = self.history[-2:]
        if len(recent) < 2:
            return False
        speakers = [line.split("：", 1)[0] for line in recent]
        if not all(speakers):
            return False
        if any(name == self.bot_name for name in speakers):
            return False        # 其中一条是自己说的，就不算"别人在聊"
        return speakers[0] != speakers[1]

    def decide(self, incoming: Any) -> Decision:
        text = getattr(incoming, "text", "") or ""
        if self.mode == "off":
            return Decision(True, "forced", "门控关闭", role="answer")

        if _at_me(getattr(incoming, "segments", None),
                  getattr(incoming, "self_id", 0), text):
            return Decision(True, "mention", "被点名", role="answer",
                            angle="直接回应点名", confidence=1.0)

        if self.mode == "mention":
            return Decision(False, "semantic", "未点名（mention 模式）")

        if self.call is None:
            return Decision(False, "fallback", "未配置分类器")

        if self._two_others_talking():
            return Decision(False, "semantic", "别人正在互相接话")

        context = "\n".join(self.history[-self.context_lines:]) or "（无）"
        prompt = PROMPT.format(
            context=context,
            sender=getattr(incoming, "sender_name", "") or
            str(getattr(incoming, "user_id", "")),
            message=text[:500])
        try:
            raw = self.call(prompt)
        except Exception as exc:
            return Decision(False, "fallback", f"判定异常：{exc}")

        parsed = parse(raw)
        respond = bool(parsed["respond"]) and \
            parsed["confidence"] >= self.min_confidence
        return Decision(respond, "semantic", parsed["reason"],
                        role=parsed["role"] if respond else "",
                        angle=parsed["angle"] if respond else "",
                        confidence=parsed["confidence"])
