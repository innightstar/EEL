"""图片理解：用一个 OpenAI 兼容的视觉端点把图变成文字。

## 为什么是"转文字"而不是"换模型"

DSH 当前的路由里没有多模态模型（DeepSeek 只有 flash / v4-pro，ACP 也声明
`image: false`）。所以没法"切多模态"。

可行的是**外挂**：图片先用视觉端点描述成文字，再作为上下文喂给文本模型。
对 agent 来说，它收到的仍然是文字——但这部分文字里有图的内容。

## 配置（任一可用即可）

```
VISION_BASE_URL=https://…/v1     # OpenAI 兼容
VISION_API_KEY=…
VISION_MODEL=…
```

ARK 兼容端点把 `VISION_BASE_URL` 写成 `https://ark.cn-beijing.volces.com/api/v3`，
`VISION_MODEL` 写成方舟的模型 id 即可。

**没配置就静默跳过**——不要让图片处理把整个对话卡住。
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

PROMPT = ("用两三句话描述这张图：主体是什么、有没有文字（原文照抄）、"
          "整体色调与风格。只描述你看得到的，不要猜。")


@dataclass
class VisionConfig:
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout: float = 60.0

    @property
    def ready(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    @classmethod
    def from_env(cls) -> "VisionConfig":
        def pick(*names: str) -> str:
            for name in names:
                value = os.environ.get(name, "").strip()
                if value:
                    return value
            return ""

        return cls(
            base_url=pick("VISION_BASE_URL", "ARK_BASE_URL"),
            api_key=pick("VISION_API_KEY", "ARK_API_KEY"),
            model=pick("VISION_MODEL"),
        )


def describe(path: Path | str, config: VisionConfig,
             question: str = PROMPT) -> str:
    """调视觉端点描述图片。失败抛 RuntimeError，由调用方决定怎么降级。"""
    if not config.ready:
        raise RuntimeError("视觉端点未配置（VISION_BASE_URL/API_KEY/MODEL）")
    data = Path(path).read_bytes()
    suffix = Path(path).suffix.lower().lstrip(".") or "png"
    if suffix == "jpg":
        suffix = "jpeg"
    payload = {
        "model": config.model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {
                "url": f"data:image/{suffix};base64,"
                       f"{base64.b64encode(data).decode()}"}},
        ]}],
        "max_tokens": 900,
    }
    url = config.base_url.rstrip("/") + "/chat/completions"
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"authorization": f"Bearer {config.api_key}",
                 "content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=config.timeout) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"视觉端点 HTTP {exc.code}：{detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"视觉端点不可用：{type(exc).__name__}: {exc}") from exc
    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError(f"视觉端点没有返回 choices：{str(body)[:160]}")
    message = choices[0].get("message") or {}
    content = message.get("content")
    text = content if isinstance(content, str) else json.dumps(
        content, ensure_ascii=False)
    text = (text or "").strip()
    if text:
        return text

    # 正文空而推理非空：DeepSeek 这类模型会先把 token 花在 reasoning 上。
    # 不能返回空串（上层会当成"没描述"静默丢掉），要么取推理里的结论，要么明确报错。
    reasoning = str(message.get("reasoning_content") or "").strip()
    if reasoning:
        tail = reasoning.splitlines()[-3:]
        summary = " ".join(line.strip() for line in tail if line.strip())
        if summary:
            return summary[:600]
    raise RuntimeError("视觉端点只返回了推理，没有正文（可提高 max_tokens）")


def annotate(segments: list[dict], config: VisionConfig) -> list[str]:
    """给消息段里每张图补一句描述；返回描述列表（失败的不编）。"""
    notes: list[str] = []
    for segment in segments:
        if segment.get("type") != "image":
            continue
        local = (segment.get("data") or {}).get("local")
        if not local:
            continue
        try:
            notes.append(describe(local, config))
        except RuntimeError as exc:
            notes.append(f"（图片无法解析：{exc}）")
    return notes
