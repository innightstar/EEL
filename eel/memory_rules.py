"""强制落盘：每轮都评估"这轮有没有值得记的"，不靠 agent 自觉。

## 三种失败模式，对应三条规则

| 失败 | 规则 |
|---|---|
| agent 压根不评估 | **R1 每轮必评**：每轮都跑一次抽取调用，不允许"想起来才记" |
| 评估了但漏掉明显的事实 | **R2 声明句必解释**：检测到「我叫/我喜欢/记住/以后都」这类陈述，抽取却返回空 → 强制二次抽取；仍空则记 debt |
| 记了但互相矛盾 | **R3 同键覆盖**：靠 `key` + `supersedes` 保证可追溯，不静默改历史 |

`debt`（记忆欠账）是一个计数器：连续 N 轮"该记没记"就把它带进下一轮的提示里，
让 agent 知道"我欠着账"。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

EXTRACT_PROMPT = """从下面这一轮对话里，抽出**值得长期记住**的信息。

用户说：
{user}

助手回：
{assistant}

只抽这五类，其余一律不抽：
- fact       客观事实（"项目叫 EEL"、"部署在 D 盘"）
- preference 偏好（"喜欢简短回答"、"不要用感叹号"）
- decision   已定的决定（"用 Redis 当 L2"）
- constraint 硬约束（"绝不能泄露密钥"、"不要自动发消息"）
- entity     人物/项目/别名（"主人=2651208410"、"大肥鱼=鲸鱼娘"）

**不要抽**：寒暄、临时问题、助手自己的猜测、你无法确认的内容。

输出严格 JSON：
{{"memories": [{{"kind": "五类之一", "key": "短标签(<=40字)",
                 "value": "一句话(<=300字)", "confidence": 0到1}}],
  "nothing_reason": "如果一条都没有，说明为什么"}}

没有可记的就返回空数组，并在 nothing_reason 里写原因。不要为了交差硬编。
"""

# 陈述句特征：出现就要求"存了或解释为什么不存"
DECLARATIVE = re.compile(
    r"(我叫|我是|我的名字|叫我|记住|记一下|以后都|以后别|别再|我喜欢|我不喜欢|"
    r"我们|我的项目|我的号码|称呼|别名|务必|一定|永远|绝不|不能)")

FORCE_PROMPT = """上一轮**没有**抽出任何记忆，但用户这句话里有明确的陈述：
「{user}」

再检查一次：这句话里有没有应该长期记住的事实、偏好、决定或约束？
如果确实没有（比如只是提问或寒暄），返回空数组并把 nothing_reason 写成
「确认为提问/寒暄，无信息」。
如果刚才漏了，这次补上。

输出同样的 JSON 格式：{{"memories": [...], "nothing_reason": "..."}}"""


@dataclass
class ExtractResult:
    memories: list[dict[str, Any]] = field(default_factory=list)
    nothing_reason: str = ""
    raw: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"count": len(self.memories), "nothing_reason": self.nothing_reason,
                "error": self.error}


def _parse(text: str) -> ExtractResult:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return ExtractResult(raw=text[:300], error="抽取输出不是 JSON")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return ExtractResult(raw=text[:300], error="抽取输出不是合法 JSON")
    memories = [m for m in (data.get("memories") or [])
                if isinstance(m, dict)]
    return ExtractResult(memories=memories,
                         nothing_reason=str(data.get("nothing_reason") or "")[:200],
                         raw=text[:300])


def looks_declarative(text: str) -> bool:
    return bool(DECLARATIVE.search(text or ""))


def extract(user_text: str, assistant_text: str,
            call: Callable[[str], str]) -> ExtractResult:
    prompt = EXTRACT_PROMPT.format(user=user_text[-800:],
                                   assistant=assistant_text[:600])
    try:
        return _parse(call(prompt))
    except Exception as exc:
        return ExtractResult(error=f"抽取调用失败：{exc}")


def force_extract(user_text: str, call: Callable[[str], str]) -> ExtractResult:
    prompt = FORCE_PROMPT.format(user=user_text[-400:])
    try:
        return _parse(call(prompt))
    except Exception as exc:
        return ExtractResult(error=f"二次抽取失败：{exc}")


@dataclass
class MemoryDebt:
    """欠账：连续"该记没记"的轮数。"""

    count: int = 0
    threshold: int = 2

    def note(self, saved: int, declarative: bool) -> str:
        """返回本轮的处置：ok / forced / debt。"""
        if saved > 0:
            self.count = 0
            return "ok"
        if declarative:
            self.count += 1
            return "debt" if self.count >= self.threshold else "forced"
        return "ok"

    def hint(self) -> str:
        if self.count < self.threshold:
            return ""
        return (f"（记忆欠账 {self.count} 轮：前几轮有该记住的内容却没存。"
                f"这轮如果用户又给了事实或偏好，务必存下来。）")
