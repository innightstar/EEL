"""QQ 消息进 agent 之前的清洗。

## 为什么必须清洗

`raw_message` 里带 CQ 码：`[CQ:at,qq=242649208]`、`[CQ:reply,id=123]`。
把它们原样交给 agent，会传递两个危险信息：

1. **"这是 QQ 群"** —— agent 会试图自己回复；
2. **群号/message id** —— 它调 `send_group_msg` 时能构造出合法的引用回复。

实测后果：真实群消息被回复了**两遍**（一遍我们的桥发的纯文本，一遍 agent 自己发的引用回复）。
合成事件（没有 CQ 码、没有群背景）只回一遍——这就是证据。

## 清洗原则

- 去掉 CQ 码，只留人能读的文本；
- **不告诉** agent 任何 QQ 标识（群号、QQ 号、message id）；
- 明确告知：回复由桥发送，你不需要也不能自己发。
"""

from __future__ import annotations

import re

CQ = re.compile(r"\[CQ:[^\]]*\]")

FRAME = (
    "（你正在通过一个消息桥接回复。你的最终回答会被桥自动发送给对方，"
    "你不需要、也不应该自己调用任何消息发送接口或命令。"
    "直接给出要发给对方的正文即可。）"
)


def collapse_blank_lines(text: str, max_blank: int = 1) -> str:
    """把连续空行压缩到至多 ``max_blank`` 个，其余内容原样保留。

    空行指只含空白字符的行；保留的是这一串空行中最前面的几个，
    行尾是否带换行也保持不变。
    """
    if max_blank < 0:
        raise ValueError("max_blank 必须 >= 0")

    text = text or ""
    ends_with_newline = text.endswith("\n")
    lines = text.split("\n")
    if ends_with_newline:
        lines.pop()  # 末尾的 "" 只是最后一个换行符的产物，不是一行

    kept: list[str] = []
    blank_run = 0
    for line in lines:
        if line.strip():
            blank_run = 0
            kept.append(line)
        else:
            blank_run += 1
            if blank_run <= max_blank:
                kept.append(line)

    result = "\n".join(kept)
    return result + "\n" if ends_with_newline else result


def strip_cq(text: str) -> str:
    """去掉 CQ 码，并压掉多余空白。"""
    cleaned = CQ.sub(" ", text or "")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def for_agent(text: str) -> str:
    """给 agent 的最终输入：清洗 + 明确边界。"""
    body = strip_cq(text)
    if not body:
        body = "（对方发来了一条只有表情或图片的消息）"
    return f"{FRAME}\n\n{body}"
