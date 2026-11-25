"""上下文面积：成本不是步数，是 Σ 每步的上下文长度。

步数会骗人。`3 步 × 8k` 比 `5 步 × 2k` 更贵，但按步数看前者更优。所以：

    面积 = Σ_i  上下文长度(第 i 步)

不隔离时第 i 步的上下文正比于 i（历史累积），总面积正比于 **n²**；
委派隔离后每步有上界，总面积退回 **n**。这就是长任务上分层的真正收益，
也是"把全部背景一次注入"这种假优化现形的地方。

token 数是**估算**（没有分词器）：CJK 按每字 1、其余按每 4 字符 1。这个精度
对"选哪条路线更省"够用，对"精确计费"不够——后者应该接真实 tokenizer。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable

from .model import Asset


CJK_RANGE = ("\u4e00", "\u9fff")
CHARGE_PER_HANDLE = 8   # 一个句柄名 + 取值的框架开销
BASE_PER_STEP = 16      # 单步固定开销（指令骨架、格式）

# 估算本身有误差（没有分词器，±20% 很正常）。所以"面积差"必须超过材料显著度
# 才算数——否则几个 token 的估算噪声会被当成真实收益或亏损。
MIN_AREA_RELATIVE = 0.05


def text_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if CJK_RANGE[0] <= ch <= CJK_RANGE[1])
    other = len(text) - cjk
    return cjk + (other + 3) // 4


def instruction_tokens(asset: Asset) -> int:
    """这条资产注入上下文时的成本。

    只算**真正进入 prompt 的部分**：动作规格 + 声明要读的句柄。
    `notes` / `why` 是给人看的元数据，不注入——把它们算进来会造成一个
    反向激励：写得越清楚越"昂贵"，于是文档会被优化掉。
    """
    cost = BASE_PER_STEP
    if asset.action is not None:
        cost += text_tokens(asset.action.tool) + value_tokens(asset.action.args)
    cost += CHARGE_PER_HANDLE * (len(asset.reads) + len(asset.expects))
    return cost


def value_tokens(payload: Any) -> int:
    try:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(payload)
    return text_tokens(raw)


@dataclass(frozen=True)
class CostVector:
    steps: int
    area: int

    def to_dict(self) -> dict[str, int]:
        return {"steps": self.steps, "area": self.area}


def sum_area(areas: Iterable[int]) -> int:
    return sum(areas)
