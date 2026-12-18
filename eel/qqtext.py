"""QQ 消息进 agent 之前的渲染：**给身份，不给 message_id**。

## 两个必须解决的老问题

1. **不知道谁在说话**：群里有好几个人，agent 只能看到一串文字，分不清谁是谁。
2. **只有纯文本**：图片、表情、@、引用全部丢掉。

## 为什么当初会丢

为了防 agent 自己调 OneBot API 发消息，我把 CQ 码整个洗掉了。
但 CQ 码里混着两类东西：

| 该给的 | 不该给的 |
|---|---|
| 发送者昵称、群号、消息类型 | `message_id`（能构造引用回复的钥匙） |
| 图片 URL、表情 id、@ 对象 | 原始 CQ 串（它可能照着拼一条发出去） |

所以正确做法不是"全删"，是**结构化成文本**：给身份与内容，不给可复用的发送凭据。

## 渲染结果

```
（桥接说明…）

[场景] 群聊 263735866 · 发送者 菲尔摩杰格(2651208410)
[内容] 这图什么意思 [图片 https://…] [表情 178]
```

私聊时场景写成 `私聊 · 发送者 昵称(QQ)`。
"""

from __future__ import annotations

import re

CQ = re.compile(r"\[CQ:([^\],]+)((?:,[^\]]*)?)\]")

FRAME = (
    "（你正在通过一个消息桥接回复。你的最终回答会被桥自动发送给对方，"
    "你不需要、也不应该自己调用任何消息发送接口或命令。"
    "直接给出要发给对方的正文即可。"
    "图片等媒体已存到本地路径，可用读图工具查看。"
    "提示里若有 [已知] 块，那是持久记忆层（跨会话保留）里的事实，"
    "可以直接使用；没有 [已知] 块就是还没存过，不要假装记得。）"
)

_FRAME_HEAD = "（你正在通过一个消息桥接回复"

# 消息段里值得转成文字的类型；其余忽略，不猜
SEGMENT_LABELS = {
    "image": "图片",
    "face": "表情",
    "mface": "表情",
    "record": "语音",
    "video": "视频",
    "file": "文件",
    "forward": "合并转发",
    "json": "卡片",
    "xml": "卡片",
}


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
    """去掉 CQ 码，压掉多余空白。"""
    cleaned = CQ.sub(" ", text or "")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def render_segments(segments, fallback_text: str = "") -> str:
    """把消息段转成可读文本：文字原样，其他类型标出来并带可用凭据。"""
    parts: list[str] = []
    for segment in segments or []:
        kind = str(segment.get("type") or "")
        data = segment.get("data") or {}
        if kind == "text":
            text = strip_cq(str(data.get("text") or ""))
            if text:
                parts.append(text)
        elif kind == "at":
            target = str(data.get("qq") or "")
            parts.append("@所有人" if target == "all" else f"@({target})")
        elif kind == "reply":
            parts.append("[回复某条消息]")
        elif kind == "record":
            parts.append("[语音]")
        else:
            label = SEGMENT_LABELS.get(kind)
            if not label:
                continue
            local = str(data.get("local") or "")
            detail = (f"本地 {local}" if local
                      else str(data.get("url") or data.get("file")
                               or data.get("id") or ""))
            parts.append(f"[{label} {detail}]".replace(" ]", "]") if detail
                         else f"[{label}]")
    if not parts:
        text = strip_cq(fallback_text)
        return text or "（对方发来了一条空消息）"
    return " ".join(parts)


def render(incoming) -> str:
    """带场景与身份的完整输入。"""
    if incoming.scope == "group":
        scene = f"群聊 {incoming.peer_id}"
    else:
        scene = "私聊"
    who = incoming.sender_name or ""
    uid = incoming.user_id
    header = f"[场景] {scene} · 发送者 {who}({uid})" if who else \
             f"[场景] {scene} · 发送者 QQ {uid}"
    body = render_segments(incoming.segments, incoming.text)
    return f"{FRAME}\n\n{header}\n[内容] {body}"


def for_agent(text) -> str:
    """统一入口：Incoming 会被渲染；已渲染过的字符串原样返回（幂等）。"""
    if hasattr(text, "segments") and hasattr(text, "scope"):
        return render(text)
    text = str(text or "")
    if text.startswith(_FRAME_HEAD):
        return text                       # 已经渲染过，别再套一层
    body = strip_cq(text) or "（对方发来了一条只有表情或图片的消息）"
    return f"{FRAME}\n\n[内容] {body}"



def is_no_reply(text: str) -> bool:
    """Agent 用 [[不回]] 标记表示"这轮不接话"。"""
    import re

    raw = str(text or "").strip()
    return re.search(r"\[\[不回\]\]|\[不回\]|（不回）", raw) is not None
