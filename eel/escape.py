"""逃生出口：用户随时的「归档 / 结束任务」，并触发任务回归训练。

## 为什么需要它

四态终局（done / refused / failed / abandoned）都是**系统**的判断。但真实使用里
最常见的一种结束是**用户说"就到这里"**——任务没做完、也没失败，只是不做了。
这种结束如果被记成 failed，会污染统计；如果直接丢弃，这次执行就白跑了。

所以加第五态 `archived`：**主动结束，但这次执行仍然算训练材料。**

## 表现形式

像 skill 一样可以被点名调用，名字接受中英文：

```
archive / 归档        → 收尾并把这次执行回归成候选路线
end / 结束 / 结束任务  → 同上（语义上更"不做了"，但训练上等价）
```

## 归档之后做什么

不是简单存个日志，而是**任务回归训练**（`eel/regress.py`）：

1. 从 trace 里取出**成功执行过**的步骤（失败步骤不进路线）；
2. 按 trace 顺序拼成一个 Subgraph（每条 flow 带 tool / reads / writes / 期望）；
3. 走 `subgraph.merge` 校验边界，产出一条**候选路线**；
4. 候选路线标 `provenance=archive-regression`，落 `archive/<task>.json`。

候选**不入库**——它还要过验收（C19）。归档只负责"把经验取出来"，不负责
"认定它是对的"。

## 一个诚实的限制

真正的"跑到一半被打断"需要在 `Runner` 的循环里插钩子。当前实现是在
**可打断点**检查（任务开始前、任务结束后），最细到一次任务。
这条写在文档里，免得以为它能随时掐断。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

ARCHIVE = "archive"
END = "end"

ALIASES = {
    "archive": ARCHIVE, "归档": ARCHIVE,
    "end": END, "结束": END, "结束任务": END, "finish": END, "stop": END,
}


class UnknownEscape(KeyError):
    """说了个不认识的逃生动作。列出可用名字，别让人猜。"""


def resolve(name: str) -> str:
    key = (name or "").strip().lower()
    if key in ALIASES:
        return ALIASES[key]
    raise UnknownEscape(
        f"不认识的逃生动作 {name!r}；可用："
        + "、".join(sorted({k for k in ALIASES if k.isascii()}))
        + " / "
        + "、".join(sorted({k for k in ALIASES if not k.isascii()})))


@dataclass
class Request:
    action: str
    reason: str = ""
    at: str = ""

    def describe(self) -> str:
        return f"{self.action}（{self.reason or '用户主动'}）"


def request(name: str, reason: str = "") -> Request:
    """用户点名要结束。只做解析，不做副作用。"""
    import time

    return Request(action=resolve(name), reason=reason,
                   at=time.strftime("%Y-%m-%dT%H:%M:%S"))


@dataclass
class Watch:
    """在可打断点检查"用户是否已经喊停"。

    真实接入时 `should_escape` 可以是：读一个信号文件、查一个队列、看 UI 状态。
    测试里直接给一个闭包。
    """

    should_escape: Callable[[], str | None] = lambda: None
    fired: list[Request] = field(default_factory=list)

    def check(self) -> Request | None:
        signal = self.should_escape()
        if not signal:
            return None
        req = request(signal)
        self.fired.append(req)
        return req
