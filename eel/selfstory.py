"""自画像：它对自己的叙述，不是人设配置。

## 和 persona 的区别

| | persona（L0 设定） | 自画像（这一层） |
|---|---|---|
| 谁写的 | 人（监管层） | **它自己**，从经历里提炼 |
| 变不变 | 极少数修正案 | 定期重写 |
| 内容 | 我是谁、不能做什么 | 我最近在想什么、我在意什么、我承认不知道什么 |
| 作用 | 边界 | **连续性** |

没有这一层，它每次重启都是"同一个 prompt 的新实例"；有了这一层，
它至少有"我前几天在意过这件事"的痕迹。

## 结构

```json
{"version": 3, "updated_at": "...",
 "story": "我住在 DSH 里…最近在帮人调哨兵…",
 "interests": ["可回退的设计", "记忆怎么不越记越乱"],
 "opinions": [{"about": "主动发言", "stance": "宁可少说", "why": "群聊里抢话比不接话烦"}],
 "known_gaps": ["我没读过 redis 源码"],
 "sources": ["private-2651208410", "group-263735866"]}
```

## 铁律

1. **只能从已有记忆/设定里提炼**，不许编造没发生过的事（有 `sources` 字段可查）
2. **已知的不知道要写进去**（`known_gaps`）——人格不是"什么都会"
3. **版本化**：每次重写存历史，可回退
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROMPT = """你在整理**自己的**自画像。不是人设（那是别人给你定的），
是你从最近的经历里提炼出来的"我是谁、我在意什么、我承认不知道什么"。

最近的记忆和认知：
{material}

你之前的自画像：
{previous}

要求：
1. **只写有依据的东西**：能对应到上面的材料。没发生过的事不要写。
2. `story` 用第一人称，150 字以内，像在跟新朋友介绍自己。
3. `interests`：最近真正花时间在上面的东西，最多 4 条。
4. `opinions`：你对某件事的立场（可以和人不同）。每条要有 `why`。
5. `known_gaps`：你明确知道自己不知道的，最多 4 条。
6. 不要复述人设条款，写"经历"。

输出严格 JSON：
{{"story": "...", "interests": ["..."],
  "opinions": [{{"about": "...", "stance": "...", "why": "..."}}],
  "known_gaps": ["..."]}}
"""


@dataclass
class SelfStory:
    version: int = 0
    updated_at: str = ""
    story: str = ""
    interests: list[str] = field(default_factory=list)
    opinions: list[dict[str, str]] = field(default_factory=list)
    known_gaps: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    # 主题被研究过的次数：一次性的探索不该写进"兴趣"
    topic_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "updated_at": self.updated_at,
                "story": self.story, "interests": list(self.interests),
                "opinions": list(self.opinions),
                "known_gaps": list(self.known_gaps),
                "sources": list(self.sources),
                "topic_counts": dict(self.topic_counts)}

    def render(self, max_chars: int = 420) -> str:
        if not self.story:
            return ""
        lines = [f"[自画像 v{self.version}] {self.story[:max_chars]}"]
        if self.interests:
            lines.append("在意：" + "、".join(self.interests[:3]))
        if self.opinions:
            item = self.opinions[0]
            lines.append(f"看法：{item.get('about')}——{item.get('stance')}")
        if self.known_gaps:
            lines.append("承认不知道：" + "；".join(self.known_gaps[:2]))
        return "\n".join(lines)


def _norm(topic: str) -> str:
    import re

    raw = str(topic or "").strip()
    raw = re.sub(r"[\s，。：:、；;,.!?！？「」『』（）()]", "", raw)
    return raw[:40]


def reinforce(story: "SelfStory", learned: list[str],
              resolved: list[str] | None = None,
              topic: str | None = None,
              threshold: int = 2) -> "SelfStory":
    """把探索结果写回自画像。

    ## 为什么 `learned` 不再直接进 interests

    之前每次探索都把所有 finding 的 key 塞进 interests，结果：
    错查了一次 `fact/x`，interests 变成 "Factur-X的定义 / Factur-X与ZUGFeRD的关系…"；
    查了一次 `你是fw吧`，变成 "中文网络用语 fw = 废物…"。

    **一次性的探索不等于"我在意"**。现在：
    - `topic` 被研究一次 → 计数 +1（记在 `topic_counts`）
    - 计数达到阈值（默认 2）→ 才进入 `interests`
    - `learned` 只用于日志/记忆，不影响 interests

    `known_gaps` 仍按 `resolved` 移除。
    """
    resolved = resolved or []
    if resolved:
        story.known_gaps = [
            gap for gap in story.known_gaps
            if not any(_overlaps(gap, done) for done in resolved)
        ]
    if topic:
        key = _norm(topic)
        if key:
            story.topic_counts[key] = story.topic_counts.get(key, 0) + 1
            if story.topic_counts[key] >= threshold:
                ordered = [key] + [item for item in story.interests
                                   if item != key]
                story.interests = ordered[:4]
    return story


def _overlaps(gap: str, done: str) -> bool:
    gap = (gap or "").strip()
    done = (done or "").strip()
    if not gap or not done:
        return False
    return gap in done or done in gap


@dataclass
class StoryStore:
    path: Path
    history: Path | None = None

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if self.history is None:
            self.history = self.path.with_suffix(".history.jsonl")

    def load(self) -> SelfStory:
        if not self.path.exists():
            return SelfStory()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return SelfStory()
        return SelfStory(
            version=int(raw.get("version") or 0),
            updated_at=str(raw.get("updated_at") or ""),
            story=str(raw.get("story") or ""),
            interests=list(raw.get("interests") or []),
            opinions=[o for o in (raw.get("opinions") or [])
                      if isinstance(o, dict)],
            known_gaps=list(raw.get("known_gaps") or []),
            sources=list(raw.get("sources") or []),
            topic_counts={str(k): int(v) for k, v in
                          (raw.get("topic_counts") or {}).items()
                          if isinstance(v, (int, float))})

    def save(self, story: SelfStory, reason: str = "") -> SelfStory:
        story.version = self.load().version + 1
        story.updated_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(story.to_dict(), ensure_ascii=False,
                                        indent=2), encoding="utf-8")
        try:
            with self.history.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": story.updated_at,
                                     "version": story.version,
                                     "reason": reason,
                                     "story": story.story},
                                    ensure_ascii=False) + "\n")
        except OSError:
            pass
        return story


def build_material(memories: list[dict[str, Any]],
                   lore: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    own = [m for m in memories
           if str(m.get("key") or "").startswith("self/")]
    if own:
        lines.append("我自己的动作：")
        for item in own[:8]:
            lines.append(f"  · {str(item.get('value'))[:80]}")
        lines.append("")
    for item in memories[:20]:
        lines.append(f"- [{item.get('kind')}] {item.get('key')}："
                     f"{str(item.get('value'))[:80]}")
    for item in lore[:6]:
        lines.append(f"- 设定：{item.get('name')}——"
                     f"{str(item.get('cognition'))[:80]}")
    return "\n".join(lines) or "（几乎没有材料）"


def parse(raw: str) -> dict[str, Any]:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}
    return {
        "story": str(data.get("story") or "")[:600],
        "interests": [str(x)[:40] for x in (data.get("interests") or [])][:4],
        "opinions": [
            {"about": str(o.get("about") or "")[:40],
             "stance": str(o.get("stance") or "")[:80],
             "why": str(o.get("why") or "")[:120]}
            for o in (data.get("opinions") or []) if isinstance(o, dict)
        ][:4],
        "known_gaps": [str(x)[:60] for x in (data.get("known_gaps") or [])][:4],
    }


def update(store: StoryStore, memories: list[dict[str, Any]],
           lore: list[dict[str, Any]], call: Any,
           reason: str = "定期重写") -> SelfStory:
    """用模型把自己的经历重写成自画像；解析失败就保持原样。"""
    previous = store.load()
    prompt = PROMPT.format(material=build_material(memories, lore),
                           previous=json.dumps(previous.to_dict(),
                                               ensure_ascii=False)[:800])
    try:
        raw = call(prompt)
    except Exception:
        return previous
    data = parse(raw)
    if not data.get("story"):
        return previous
    story = SelfStory(
        story=data["story"], interests=data["interests"],
        opinions=data["opinions"], known_gaps=data["known_gaps"],
        sources=sorted({str(m.get("scope") or "") for m in memories
                        if m.get("scope")})[:6] or ["unknown"],
        topic_counts=dict(previous.topic_counts))
    # 重写时模型也会列出"最近学过的主题"——同样不能把一次性主题当兴趣。
    # 只保留 topic_counts 达到阈值的；之前已晋级的也保留。
    kept = [item for item in story.interests
            if previous.topic_counts.get(_norm(item), 0) >= 2]
    for item in previous.interests:
        if item not in kept:
            kept.append(item)
    story.interests = kept[:4]
    return store.save(story, reason=reason)
