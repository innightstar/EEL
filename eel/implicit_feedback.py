"""隐式反馈：每轮对话里藏着对上一轮回复的评价，把它挖出来存成信号。

## 哪些是隐式评价

| 用户这句话 | 说明上一轮 | 信号 |
|---|---|---|
| 「太长了」「啰嗦」 | 长度过头 | complaint / length |
| 「太短了」「敷衍」 | 长度不够 | complaint / length |
| 「不对」「你搞错了」 | 答错 | correction / accuracy |
| 「别吐槽」「少吐槽」 | 风格过头 | complaint / tone |
| 「别插话」 | 主动发言过头 | complaint / initiative |
| 「谢谢」「好」「嗯」 | 弱正面 | praise / general |
| 换个问法再问一遍 | 没答到 | reask / accuracy |

## 关键原则

1. **不是训练数据，是奖励信号**：我们训不了对话大模型；这些信号
   用来调行为阈值 / 记忆偏好 / 判断器，攒够了才是"训练集"。
2. **宁缺毋滥**：单句「嗯」只给低置信；一条「太长了」不能直接改设定，
   只能算一次小的负面信号。
3. **可审计**：每条信号带证据（原句）和时间，写 `feedback.jsonl`，
   永远能回查"为什么这轮心情降了"。

## 不做什么

- 不因为一句「嗯」就认为答得好（弱信号，权重 0.4）
- 不自动改 persona（风格偏好要过 `setting` 提案）
- 不对群聊里其他人说的话做权重很高的判断（他们可能不是对话对象）
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KINDS = ("praise", "complaint", "correction", "reask")
TARGETS = ("length", "accuracy", "tone", "initiative", "general")

# 关键词 → (kind, target, 基础置信度)
RULES: list[tuple[str, str, str, float]] = [
    (r"太长了|太啰嗦|啰嗦|说太多|废话|能不能短", "complaint", "length", 0.8),
    (r"太短了|敷衍|多讲点|展开一点|详细点", "complaint", "length", 0.7),
    (r"别吐槽|少吐槽|不要太毒舌", "complaint", "tone", 0.8),
    (r"别插话|别主动|少发言", "complaint", "initiative", 0.8),
    (r"不对|错了|你搞错了|不是这样|有误|胡说|乱说", "correction", "accuracy", 0.85),
    (r"没答到|答非所问|我问的是", "correction", "accuracy", 0.8),
    (r"^(谢谢|好|好的|嗯|行|可以|对的)[。!！~～]*$", "praise", "general", 0.4),
    (r"^(厉害|聪明|不错|很好|棒)[。!！~～]*$", "praise", "general", 0.6),
]

_QUESTION_HINT = re.compile(r"(什么|怎么|为什么|哪个|多少|吗|呢|？|\?)")


@dataclass
class FeedbackSignal:
    kind: str
    target: str = "general"
    valence: float = 0.0          # -1..1
    confidence: float = 0.0       # 0..1
    evidence: str = ""
    prev_reply: str = ""
    prev_ask: str = ""
    at: str = ""
    source: str = "implicit"

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "target": self.target,
                "valence": round(self.valence, 2),
                "confidence": round(self.confidence, 2),
                "evidence": self.evidence[:200],
                "prev_reply": self.prev_reply[:160],
                "prev_ask": self.prev_ask[:160],
                "at": self.at, "source": self.source}


def extract(previous: str, current: str,
            plain_only: bool = True) -> list[FeedbackSignal]:
    """从"上一句回复 + 用户这句新话"里提取反馈信号。

    返回空列表 = 这条话不带评价（大多数时候就是如此）。
    """
    text = (current or "").strip()
    if not text:
        return []
    # 太长/不属于评价的话（很长的技术问题）里出现关键词不算
    if len(text) > 120:
        return []
    signals: list[FeedbackSignal] = []
    for pattern, kind, target, confidence in RULES:
        match = re.search(pattern, text, re.I)
        if not match:
            continue
        valence = {"praise": 0.6, "complaint": -0.6,
                   "correction": -0.7, "reask": -0.4}[kind]
        signals.append(FeedbackSignal(
            kind=kind, target=target, valence=valence,
            confidence=confidence, evidence=text[:100],
            prev_reply=(previous or "")[:160],
            at=time.strftime("%Y-%m-%dT%H:%M:%S")))
        break                     # 一句只取最显眼的一条

    # 追问同一件事（换问法再问）→ 可能上轮没答到
    if not signals and _QUESTION_HINT.search(text) and (previous or ""):
        signals.append(FeedbackSignal(
            kind="reask", target="accuracy", valence=-0.2,
            confidence=0.25, evidence=text[:100],
            prev_reply=(previous or "")[:160],
            at=time.strftime("%Y-%m-%dT%H:%M:%S")))
    return signals


def record(signal: FeedbackSignal, path: Path | str,
           scope: str = "") -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({**signal.to_dict(), "scope": scope},
                            ensure_ascii=False) + "\n")


def load(path: Path | str, limit: int = 500) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    rows = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows[-limit:]


def stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_kind: dict[str, float] = {}
    by_target: dict[str, float] = {}
    total = 0.0
    for row in rows:
        weight = float(row.get("confidence") or 0) * float(
            row.get("valence") or 0)
        total += weight
        by_kind[row.get("kind", "?")] = by_kind.get(
            row.get("kind", "?"), 0.0) + weight
        by_target[row.get("target", "?")] = by_target.get(
            row.get("target", "?"), 0.0) + weight
    return {"count": len(rows), "score": round(total, 2),
            "by_kind": {k: round(v, 2) for k, v in by_kind.items()},
            "by_target": {k: round(v, 2) for k, v in by_target.items()}}


def apply(signal: FeedbackSignal, behaviour: Any) -> None:
    """把信号落成行为变化：夸了心情涨，被嫌了心情跌。

    只调行为层（可恢复），**不改设定**——风格变更要走 setting 提案。
    """
    if behaviour is None or signal.confidence < 0.5:
        return
    try:
        delta = signal.valence * signal.confidence * 0.15
        state = behaviour.state
        state.mood = max(-1.0, min(1.0, state.mood + delta))
        if signal.kind == "complaint" and signal.target == "length":
            state.energy = max(0.0, state.energy - 0.02)
        behaviour._save()
    except Exception:
        pass
