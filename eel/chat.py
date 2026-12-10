"""带分级记忆的聊天会话：上下文只放句柄，历史放本地。

## 一次 `say()` 里发生什么

```
用户输入
  ↓ record(user)          → L3 全文 / L2 热引用 / L1 视预算决定是否留全文
  ↓ build_prompt()        → 系统提示 + 逐行上下文（最近 k 轮全文 + 更早轮引用行）
  ↓ call(prompt)          → 真正发给模型的东西（可注入，便于测试）
  ↓ record(assistant)
```

## 和被它替代的做法比，差在哪

朴素做法每轮把**全部历史**塞进 prompt：token 线性增长，第 50 轮时一个
会话就撑爆窗口，而且大部分历史与当前问题无关。

分级做法把老轮次换成**一行引用 + 摘要**，需要细节时按 ref 取回（L2 热命中或 L3 读盘）。
代价是：模型可能"看不到"细节，所以每次调用都要把"可 recall"的标记放进去，
让它知道自己可以要。

## 刻意保留的两件事

1. **L1 的组装是确定性的**：同样的历史，同样的预算，拼出来的 prompt 一定一样
   （便于复现与计费）。
2. **降级不删数据**：L1 里换成引用行，L3 全文永远在。所以"忘了"是可恢复的，
   而"上下文超限"不是。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .chatmem import MemoryConfig, TieredMemory, Turn
from .cost import text_tokens
from .workspace import Workspace

SYSTEM = ("你是一个长期会话助手。历史轮次只给摘要与引用；"
          "需要细节时按 turn-xxx 索取，不要假装记得没给出的内容。")


@dataclass
class ChatSession:
    session_id: str
    cold: Workspace
    hot: Any
    call: Callable[[str], str]
    cfg: MemoryConfig = field(default_factory=MemoryConfig)
    memory: TieredMemory = field(init=False)

    def __post_init__(self) -> None:
        self.memory = TieredMemory(self.session_id, self.cold, self.hot, self.cfg)

    # ---- 组装 L1 ----
    def build_prompt(self, user_text: str) -> str:
        lines = [f"[system] {SYSTEM}", "", "## 会话上下文"]
        lines += self.memory.context_lines()
        lines += ["", "## 当前输入", user_text]
        return "\n".join(lines)

    # ---- 一轮对话 ----
    def say(self, user_text: str) -> dict[str, Any]:
        from .qqtext import for_agent

        user_text = for_agent(user_text)
        self.memory.record("user", user_text)
        prompt = self.build_prompt(user_text)
        reply = self.call(prompt)
        self.memory.record("assistant", reply)
        stats = self.memory.stats()
        return {"reply": reply, "prompt_tokens": text_tokens(prompt),
                "context_tokens": stats["context_tokens"],
                "full_history_tokens": stats["full_history_tokens"],
                "demoted": stats["demoted"], "prompt": prompt}

    # ---- 按需取回 ----
    def recall(self, turn_id: str) -> Turn:
        return self.memory.recall(turn_id)


def naive_tokens(turns: list[Turn]) -> int:
    """对照基线：不分级时每轮要背多少上下文（全部历史）。"""
    return sum(t.tokens for t in turns)
