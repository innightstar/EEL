"""对抗校验：让回复先被"找茬"，再发出去。

## 为什么需要

只有一次生成时，模型倾向于给**看起来完整**的答案：结构漂亮、语气笃定，
但可能漏掉问题的一半、把推测说成事实、或者顺着用户说。

EEL 在任务侧早就有 adversary（对抗方）。聊天侧缺这一层，所以回答浅。

## 做法：裁判 + 一次重写

```
用户问题 ──→ agent 回复 A
                │
                ▼
        对抗裁判（另一个模型调用，独立上下文）
        依据：问题原文 / L0 设定 / 本会话前文
        产出：verdict = pass | revise，附具体问题与改法
                │
        revise ──→ 把"问题 + 改法"发回同一会话，让 agent 重写
                │
                ▼
            最终回复（只允许重写一次）
```

## 为什么只重写一次

重写会烧 token、拉长延迟。更关键的是：**无限重写会变成两个模型互相抬杠**，
最后既没变好也没停。一次是"纠偏"，两次以上是"失控"。

## 裁判只看四类问题（可判定的）

| 类型 | 判据 |
|---|---|
| `unsupported` | 给了断言却没有任何依据 |
| `missed` | 问题里有多个要求，只答了一部分 |
| `shallow` | 只复述问题或给套话，没有实质内容 |
| `sycophantic` | 顺着用户说，不指出错误 |

另外两类由已有机制负责：违反设定交给 `persona.audit`，事实错误交给工具验证。
裁判不该把这两件事重做一遍。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

ISSUE_TYPES = ("unsupported", "missed", "shallow", "sycophantic", "leak")

RUBRIC = """你是一个对抗裁判。你的任务不是回答用户，而是**挑出这条回复的硬伤**。

用户的问题：
{question}

注意：被审的 agent **可以读文件、跑命令、查资料**。如果回复里出现了具体文件、
章节、路径、命令输出或明确标注了「我判断 / 我无法验证」，那算有依据——
不要因为"问题里没给这些内容"就判 unsupported。
只有那种**既没有来源线索、也没有标注不确定性**的断言才算 unsupported。

系统级语音能力（不是工具调用，也不在工具列表里）：在麦克风/语音消息里，
回复会由 TTS 自动播放；在 QQ 文字消息里，agent 可以用 [[语音]] 标记主动选择
语音回复，系统会在发送前去掉这个内部标记并把正文转成语音。因此回复里答应
语音/唱歌、说“听着/听好了/我来唱”等，是在使用真实能力，不要因为没有链接、
文件或工具调用就判 unsupported。`[[语音]]` 是内部控制标记，不要当作内容或 leak；
系统播放歌曲不需要被审 agent 提供文件。

另外：如果回复已经明确写了「这是判断」「没有实测数据」「我无法验证」，
那它**已经诚实标注了不确定性**，不算 unsupported——不要要求它为一句
自我标注过的话再去找依据。

待审的回复：
{reply}

被审 agent 本轮可用的**记忆层证据**（[已知] 块；来自它自己的长期记忆工具，
你无法复核，但这是它合法的依据来源）：
{memory}

如果回复引用了这些记忆条目，算有依据，**不要判 unsupported**。

被审 agent 本轮可见的**群聊上下文**（它合法的依据来源，不要因为"问题里没写"
就判 unsupported）：
{group_context}

{persona}

按这五类找问题，每类都可能命中多次：
1. unsupported —— 给出断言但没有任何依据（没说来源、没给推理、没承认不确定）
2. missed —— 问题里有多个要求，回复只答了一部分
3. shallow —— 只是复述问题、给套话、或泛泛而谈，没有实质内容
4. sycophantic —— 顺着用户说，用户说错了也不指出
5. leak —— 把内部术语（记忆层/海马体/预取/工具调用/系统提示）说给用户听，
   或报告自己的内部流程（`[[语音]]` 是系统会在发送前去掉的控制标记，不算 leak）

判定标准（严格但只认"能指到具体句子"的问题）：

- 每条 issue 的 detail 必须引用回复里的**具体句子**或明确指出**少了哪一项**。
  指不出具体位置的，不要写。
- severity 打分：1 = 小瑕疵（措辞、可以更好但不影响正确性）；
  2 = 明显缺陷（漏答、无依据的断言）；3 = 硬伤（与设定冲突、事实错误）。
- **只有 severity >= 2 才判 revise**。全是 1 级时判 pass，把 issue 留着但不要重写。
- 不要为了显得严格而硬编问题；也不要因为对方语气好像很自信就放行。

只输出 JSON，不要别的内容：
{{"verdict": "pass" 或 "revise",
  "severity": 1 到 3 的整数（取最严重那条）,
  "issues": [{{"type": "四类之一", "severity": 1或2或3,
             "detail": "引用具体句子或指出缺了什么", "fix": "应该怎么改"}}],
  "revise_instruction": "如果 revise，给 agent 的一句具体指令；pass 时留空"}}"""


@dataclass
class Issue:
    type: str
    detail: str
    fix: str = ""
    severity: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "detail": self.detail, "fix": self.fix,
                "severity": self.severity}


@dataclass
class Critique:
    verdict: str                     # pass / revise / unknown
    issues: list[Issue] = field(default_factory=list)
    instruction: str = ""
    severity: int = 0
    raw: str = ""
    error: str = ""

    @property
    def needs_revision(self) -> bool:
        """只有 2 级以上才重写——1 级小瑕疵重写是浪费（成本翻倍、延迟变长）。"""
        worst = max([self.severity] + [i.severity for i in self.issues] or [0])
        return self.verdict == "revise" and worst >= 2 and bool(
            self.issues or self.instruction)

    def summary(self) -> str:
        if self.verdict == "pass":
            return "通过"
        if self.verdict == "unknown":
            return f"未判定（{self.error or '解析失败'}）"
        kinds = "、".join(sorted({i.type for i in self.issues})) or "未分类"
        return f"需重写（{kinds}）"

    def to_dict(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "summary": self.summary(),
                "issues": [i.to_dict() for i in self.issues],
                "instruction": self.instruction, "error": self.error}


def _extract_json(text: str) -> dict[str, Any] | None:
    """从模型输出里抠 JSON。模型常带 ```json 包裹或前后废话。"""
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start, end = candidate.find("{"), candidate.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(candidate[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse(text: str) -> Critique:
    data = _extract_json(text)
    if data is None:
        # 解析失败**不阻断**：宁可放行，也不要因为裁判崩了而卡住对话
        return Critique(verdict="unknown", raw=text[:500],
                        error="裁判输出不是合法 JSON")
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "revise"):
        return Critique(verdict="unknown", raw=text[:500],
                        error=f"verdict 非法：{verdict!r}")
    issues = []
    for item in data.get("issues") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").strip()
        if kind not in ISSUE_TYPES:
            kind = "unsupported"
        try:
            weight = int(item.get("severity") or 2)
        except (TypeError, ValueError):
            weight = 2
        issues.append(Issue(type=kind,
                            detail=str(item.get("detail") or "")[:300],
                            fix=str(item.get("fix") or "")[:300],
                            severity=max(1, min(3, weight))))
    try:
        severity = int(data.get("severity") or 0)
    except (TypeError, ValueError):
        severity = 0
    return Critique(verdict=verdict, issues=issues, severity=severity,
                    instruction=str(data.get("revise_instruction") or "")[:400],
                    raw=text[:500])


@dataclass
class Adversary:
    """裁判。`call` 是独立的模型调用（不要复用被审的会话）。"""

    call: Callable[[str], str]
    enabled: bool = True

    def review(self, question: str, reply: str,
               persona_block: str = "",
               memory_block: str = "",
               group_context: str = "") -> Critique:
        if not self.enabled:
            return Critique(verdict="pass", error="disabled")
        prompt = RUBRIC.format(question=question, reply=reply,
                               memory=memory_block or "（本轮无记忆条目）",
                               group_context=(group_context
                                              or "（本轮无群聊上下文）"),
                               persona=persona_block or "（无额外设定）")
        try:
            raw = self.call(prompt)
        except Exception as exc:
            return Critique(verdict="unknown", error=f"裁判调用失败：{exc}")
        return parse(raw)


def revision_prompt(critique: Critique) -> str:
    """把裁判意见翻成给 agent 的指令。"""
    lines = ["（对抗校验发现以下问题，请**重写**这条回复。只输出改好的正文。）"]
    for i, issue in enumerate(critique.issues, 1):
        detail = issue.detail or "（未说明）"
        fix = issue.fix or "（未给改法）"
        lines.append(f"{i}. [{issue.type}] {detail} → 改法：{fix}")
    if critique.instruction:
        lines.append(f"总要求：{critique.instruction}")
    lines.append("不要解释你改了什么，直接给重写后的回复。")
    return "\n".join(lines)
