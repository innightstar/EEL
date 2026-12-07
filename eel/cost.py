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
import re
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


# 单个句柄在上下文里最多计入多少 token。
#
# 为什么必须封顶：面积要度量的是**决策成本**，不是数据体积。真实系统里一大坨数据
# 放在文件/工具里，进上下文的只是"句柄 + 摘要"。不封顶的话，同一条路线在 300 行
# 数据上会比 30 行"贵"十倍，于是"该合并哪一步"由数据量决定而不是由结构决定，
# 那个口径就没有意义了（验证实验里九个任务面积差 3.5 倍就是这么来的）。
PREVIEW_CAP = 40

# 一个句柄名在上下文里的固定成本（名字 + 结构标记）
HANDLE_OVERHEAD = 4


_PATH_LIKE = re.compile(r"^(?:[A-Za-z]:[\\/]|/)")


def _is_path(value: Any) -> bool:
    """绝对路径是**标识符**，不是数据。

    它只用来定位，模型不需要读它的字符。按长度计费会让面积随
    "沙箱目录名多长"变化——那是与任务无关的噪声（实测把 4057.5 抬到 4159.5）。
    """
    return isinstance(value, str) and bool(_PATH_LIKE.match(value))


def context_of(payload: Any) -> int:
    """一个句柄进入上下文的成本：固定开销 + 有界预览。"""
    if payload is None:
        return HANDLE_OVERHEAD
    if _is_path(payload):
        return HANDLE_OVERHEAD
    # 不递归进 dict：不变量是「每个**顶层**句柄有界」。
    # 递归会让一个嵌套很深的句柄突破上限，反而失去可预测性。
    return HANDLE_OVERHEAD + min(value_tokens(payload), PREVIEW_CAP)


def context_tokens(state: dict[str, Any]) -> int:
    """整个状态进入上下文的成本：按句柄逐个计，每个有界。

    它随**句柄数**增长（那是决策相关的），不随**数据行数**增长。
    """
    return sum(context_of(value) for value in state.values())


@dataclass(frozen=True)
class CostVector:
    steps: int
    area: int

    def to_dict(self) -> dict[str, int]:
        return {"steps": self.steps, "area": self.area}


def sum_area(areas: Iterable[int]) -> int:
    return sum(areas)
