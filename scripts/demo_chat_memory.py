"""演示：分级记忆把上下文负载转移到本地。

20 轮对话，每轮约 60 tokens。对照两种做法：

A. 朴素：每轮把全部历史塞进 prompt
B. 分级：最近 3 轮全文 + 至多 6 条引用行 + 一行折叠提示

产出 `reports/chat-memory.md`。
"""

import io
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.chat import ChatSession  # noqa: E402
from eel.chatmem import FileHot, MemoryConfig  # noqa: E402
from eel.cost import text_tokens  # noqa: E402
from eel.workspace import Workspace  # noqa: E402

OUT = ROOT / "reports" / "chat-memory.md"
WORK = ROOT / "runs" / "chat-demo"
TURNS = 20


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    if WORK.exists():
        shutil.rmtree(WORK, ignore_errors=True)
    cold = Workspace(WORK / "cold")
    hot = FileHot(WORK / "hot.jsonl")

    def call(prompt: str) -> str:
        # 不调真模型：这个演示只想看**上下文怎么长**，不是回复质量
        return "收到（演示用固定回复）"

    session = ChatSession("demo", cold, hot, call,
                          MemoryConfig(keep_recent_turns=3, max_refs=6,
                                       context_budget_tokens=600))

    rows = []
    naive_total = 0
    tiered_total = 0
    history = []
    for i in range(1, TURNS + 1):
        # 加长单轮，让"线性 vs 平台"的差别明显
        text = (f"第 {i} 轮：用户在问一个关于资产进化层的具体问题，"
                f"需要保留结论与判据，供后续引用。") * 3
        out = session.say(text)
        history.append(text_tokens(text))
        naive = sum(history) + 40          # 朴素：全部历史 + 系统提示
        tiered = out["prompt_tokens"]
        naive_total += naive
        tiered_total += tiered
        rows.append({"turn": i, "naive": naive, "tiered": tiered,
                     "context": out["context_tokens"],
                     "full": out["full_history_tokens"],
                     "demoted": out["demoted"]})

    last = rows[-1]
    lines = [
        "# 分级记忆：上下文负载转移到本地",
        "",
        "分级：**L1 瞬时**（当前 prompt）→ **L2 短期**（热引用 + TTL）→ "
        "**L3 长期**（磁盘全文）。L1 里老轮次只留一行引用，细节按 turn-id 取回。",
        "",
        f"演示：{TURNS} 轮，每轮约 60 tokens；L1 = 最近 3 轮全文 + 至多 6 条引用。",
        "",
        "| 轮 | 朴素（全历史） | 分级（本文） | 其中 L1 上下文 | 全文历史 | 已降级 |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['turn']} | {r['naive']} | {r['tiered']} | "
                     f"{r['context']} | {r['full']} | {r['demoted']} |")
    lines += [
        "",
        "## 结论",
        "",
        f"- 第 {TURNS} 轮：朴素要背 **{last['naive']}** tokens，"
        f"分级只要 **{last['tiered']}**"
        f"（**少 {1 - last['tiered'] / last['naive']:.0%}**）。"
        f"这才是要看的数——累计值会被前几轮稀释（{naive_total} → "
        f"{tiered_total}，只省 {1 - tiered_total / naive_total:.0%}）。",
        f"- 关键点：全文历史已到 {last['full']} tokens，"
        f"而 L1 稳定在 {last['context']}（{last['demoted']} 轮已降级成引用行）。"
        f"**历史继续长，上下文不再跟着长**——这才叫把负载转移到了本地。",
        "",
        "## 边界（这个演示没证明的）",
        "",
        "- **没调真模型**：只量上下文长度，没量「少了细节以后答得差多少」。",
        "- **没有检索**：现在按 turn-id 取回，不是按相关度。真实系统这里要接检索，"
        "也就是你之前提的 RAG——而「什么索引好」取决于真实查询，所以先记录、后建索引。",
        "- **L2 是本地文件**：本机没有 Redis。语义（热、TTL、易失）一样，"
        "但跨进程共享不如 Redis；换后端只换 `HotStore` 实现。",
    ]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"→ {OUT}")
    print(f"  累计：{naive_total} → {tiered_total} tokens"
          f"（省 {1 - tiered_total / naive_total:.0%}，被前几轮稀释，不是重点）")
    print(f"  最后一轮省：{1 - last['tiered'] / last['naive']:.0%}")
    print(f"  最后一轮：朴素 {last['naive']}，分级 {last['tiered']}，"
          f"L1 {last['context']}，全文 {last['full']}")


if __name__ == "__main__":
    main()
