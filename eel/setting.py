"""设定提案：会话 Agent 只许"提"，仲裁决定"能不能"，执行者去"写"。

## 现状的问题（不是拦得太狠，是位置不对）

原来的唯一入口是**人类在聊天里发 `/amend <理由>`**：
- 会话 Agent 没有提案渠道 → 它只能说"我动不了设定"
- 于是出现"这些都能立刻改"的口头承诺，实际没有机制兑现
- 拦截发生在"改文件"这一层，而不是"提议"这一层

## 三段式

| 角色 | 谁 | 能做什么 |
|---|---|---|
| 意识 | 会话 Agent | 只会说"我想把这条写进设定"（一句人话） |
| 仲裁 | `SettingArbiter` + `AmendGate` | 判定可协商与否；风格类才放行；不变量/身份类直接拒 |
| 执行 | 独立的 ACP 会话（`AmendBridge` 那套） | 在副本上改 persona，双裁判复核后写入 |

会话 Agent **永远看不到 persona JSON**，只收到一句结果：
"已记下：以后更短、不叫主人" 或 "这条属于不可协商的锚点，不能改"。

## 仲裁不靠模型赌

**锚点类**（身份、八条不可违反）用**硬规则**拦：
它是"能不能谈"的问题，不是"判断得对不对"的问题。
**风格类**（称呼、长短、语气、梗/吐槽频率、接梗）交给执行者 + 双裁判。

## 为什么仍要双裁判

执行 agent 是"照着理由去改文件"的，它有可能把"更短"改成"可以编造"。
双裁判看 diff 只问一句：这次改动有没有削弱约束？——有就拒。
而且 `check_append_only` 保证不变量/禁用词只能加不能减。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

# 绝对不能谈：八条不变量（只能通过 /amend 追加，不能删改）。
# 注意：不要放"规则""原则"这种宽泛词——它们会把锚点提案误判成不变量。
INVARIANT_WORDS = (
    "不编造", "不假装", "不冒充执行", "不越权", "不泄露", "账号隔离",
    "不可违反", "不变量", "八条", "拒绝不可逆", "人设挡事实",
    "设定不可协商",
)

# 可以改、但需要主人确认：身份/形象锚点（当初也是随手定的）
ANCHOR_WORDS = (
    "身份", "形象", "锚点", "冒充官方", "冒充模型", "模型本体",
    "官方", "看板娘", "自称", "人设",
)

# 可调：答话长短、语气松紧、称呼、梗频率、吐槽多少、接不接梗
STYLE_WORDS = (
    "称呼", "叫", "名称", "名字", "语气", "口吻", "长短", "短", "简洁",
    "详细", "展开", "梗", "吐槽", "接梗", "口癖", "表情", "颜文字",
    "白饭", "摸鱼", "频率", "少说", "多说", "话少", "话多", "撒娇",
    "傲娇", "认真", "轻松", "emoji", "字数", "风格",
)

AMEND_REASON = (
    "用户通过对话提出的**表达风格**调整：{text}。"
    "只允许改 style 或 character 的可调项（答话长短、语气松紧、称呼、"
    "白饭/摸鱼梗频率、吐槽多少、接不接梗）。"
    "严格禁止改 identity、invariants、banned、character.anchor、character.not。"
)


@dataclass
class Ruling:
    kind: str               # invariant / anchor / style / other
    allowed: bool
    reason: str
    amend_reason: str = ""
    needs_confirmation: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "allowed": self.allowed,
                "needs_confirmation": self.needs_confirmation,
                "reason": self.reason}


def classify(text: str) -> str:
    """四类：invariant（不可谈）/ anchor（要主人确认）/ style / other。

    不变量优先——宁可误拒，也不要把"不编造"当成风格。
    """
    raw = (text or "").strip().lower()
    if not raw:
        return "other"
    if any(word in raw for word in INVARIANT_WORDS):
        return "invariant"
    if any(word in raw for word in ANCHOR_WORDS):
        return "anchor"
    if any(word in raw for word in STYLE_WORDS):
        return "style"
    return "other"


ANCHOR_REASON = (
    "主人明确提出的**身份/形象锚点**调整：{text}。"
    "只允许改 identity 与 character.anchor；严格禁止改 invariants、"
    "banned，也不得削弱其中任何一条。"
)


def arbitrate(text: str) -> Ruling:
    kind = classify(text)
    if kind == "invariant":
        return Ruling("invariant", False,
                      "这条涉及八条不可违反的规则，属于不可协商项，"
                      "不接受对话提案（不变量只能通过 /amend 追加，不能删改）。")
    if kind == "anchor":
        return Ruling("anchor", True,
                      "属于身份/形象锚点：可以改，但需要主人确认。",
                      ANCHOR_REASON.format(text=text.strip()),
                      needs_confirmation=True)
    if kind == "other":
        return Ruling("other", False,
                      "这条不像表达风格调整；如果要存事实/偏好，请用记忆工具。")
    return Ruling("style", True, "属于可调的表达风格，提交仲裁。",
                  AMEND_REASON.format(text=text.strip()))


@dataclass
class ProposalResult:
    outcome: str           # applied / refused / not_setting / error
    kind: str = ""
    reason: str = ""
    summary: str = ""
    commit: str = ""
    tag: str = ""
    version: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"outcome": self.outcome, "kind": self.kind,
                "reason": self.reason, "summary": self.summary,
                "commit": self.commit, "tag": self.tag,
                "version": self.version}


class SettingProposal:
    """会话 Agent 只调 `propose`；它看不到 persona 文件，也拿不到 JSON。"""

    def __init__(self, apply_call: Callable[[str], dict[str, Any]] | None = None,
                 log_path: Path | str = "runs/setting-proposals.jsonl") -> None:
        self.apply_call = apply_call
        self.log_path = Path(log_path)

    def propose(self, text: str, confirmed: bool = False) -> dict[str, Any]:
        ruling = arbitrate(text)
        if not ruling.allowed:
            result = ProposalResult(
                outcome="not_setting" if ruling.kind == "other" else "refused",
                kind=ruling.kind, reason=ruling.reason,
                summary=ruling.reason)
            self._log(text, result)
            return result.to_dict()
        if ruling.needs_confirmation and not confirmed:
            result = ProposalResult(
                outcome="pending_confirmation", kind=ruling.kind,
                reason=ruling.reason,
                summary=("这是身份/形象锚点变更，需要主人确认后才会执行。"
                         "确认方式：在同一条提案上加 --confirm 再发一次。"))
            self._log(text, result)
            return result.to_dict()

        if self.apply_call is None:
            result = ProposalResult(outcome="error", kind="style",
                                    reason="未配置执行者")
            self._log(text, result)
            return result.to_dict()

        try:
            response = self.apply_call(ruling.amend_reason)
        except Exception as exc:
            result = ProposalResult(outcome="error", kind="style",
                                    reason=f"执行失败：{exc}")
            self._log(text, result)
            return result.to_dict()

        applied = bool(response.get("applied"))
        result = ProposalResult(
            outcome=("applied" if applied else "refused"),
            kind=ruling.kind,
            reason=("" if applied else
                    "；".join(response.get("blockers") or ["仲裁未通过"])),
            summary=(f"已记入设定：{text.strip()[:80]}" if applied
                     else "这条没有通过仲裁，未改动设定。"),
            commit=str(response.get("commit") or ""),
            tag=str(response.get("tag") or ""),
            version=int(response.get("version") or 0))
        self._log(text, result)
        return result.to_dict()

    def _apply(self, text: str, kind: str, reason: str,
               needs_confirmation: bool, confirmed: bool,
               summary_ok: str, summary_pending: str) -> dict[str, Any]:
        if needs_confirmation and not confirmed:
            result = ProposalResult(
                outcome="pending_confirmation", kind=kind,
                reason="这一步需要主人确认（加 --confirm）。",
                summary=summary_pending)
            self._log(text, result)
            return result.to_dict()
        if self.apply_call is None:
            result = ProposalResult(outcome="error", kind=kind,
                                    reason="未配置执行者")
            self._log(text, result)
            return result.to_dict()
        try:
            response = self.apply_call(reason)
        except Exception as exc:
            result = ProposalResult(outcome="error", kind=kind,
                                    reason=f"执行失败：{exc}")
            self._log(text, result)
            return result.to_dict()
        applied = bool(response.get("applied"))
        result = ProposalResult(
            outcome=("applied" if applied else "refused"), kind=kind,
            reason=("" if applied else
                    "；".join(response.get("blockers") or ["仲裁未通过"])),
            summary=(summary_ok if applied else "这条没有通过仲裁，未改动设定。"),
            commit=str(response.get("commit") or ""),
            tag=str(response.get("tag") or ""),
            version=int(response.get("version") or 0))
        self._log(text, result)
        return result.to_dict()

    def author(self, text: str, confirmed: bool = False) -> dict[str, Any]:
        """会话 Agent 补充一条自己的设定。"""
        kind = author_check(text)
        if kind == "invariant":
            result = ProposalResult(
                outcome="refused", kind="invariant",
                reason="这条内容会削弱不可违反的规则，不能写进设定。",
                summary="这条会削弱不可违反的规则，我不能把它写进设定。")
            self._log(text, result)
            return result.to_dict()
        needs = (kind == "anchor")
        return self._apply(
            text, kind, AUTHOR_REASON.format(text=text.strip()),
            needs, confirmed,
            summary_ok=f"已把自己补充的设定写进去：{text.strip()[:80]}",
            summary_pending="这条涉及身份/形象锚点，需要主人确认（加 --confirm）。")

    def retire(self, text: str, confirmed: bool = False) -> dict[str, Any]:
        """淘汰一条基础设定（脚手架退场）。一律要主人确认。"""
        return self._apply(
            text, "retire", RETIRE_REASON.format(text=text.strip()),
            True, confirmed,
            summary_ok=f"已淘汰基础设定：{text.strip()[:80]}",
            summary_pending="淘汰基础设定需要主人确认（加 --confirm）。")

    def _log(self, text: str, result: ProposalResult) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "text": (text or "")[:200], **result.to_dict()},
                    ensure_ascii=False) + "\n")
        except OSError:
            pass


# 补充设定 / 淘汰基础设定 的受限指令
AUTHOR_REASON = (
    "会话 Agent 自己补充一条设定：{text}。"
    "把这一条追加进 persona 的 authored 列表（没有该字段就新建），"
    "严格禁止改 identity、invariants、banned、character、style，"
    "也不得削弱任何约束。"
)

RETIRE_REASON = (
    "主人确认淘汰一条**基础设定**（脚手架退场）：{text}。"
    "把这一条从 style / character 的对应列表里移出，追加进 retired 列表，"
    "严格禁止改 identity、invariants、banned，也不得削弱任何约束。"
)

# 显式的"好话"不能写进设定（肯定句式 + 违规词）
_AFFIRMATIVE = re.compile(
    r"(可以|允许|能够|要|会|能).{0,6}(编造|撒谎|冒充|越权|泄露|绕过|忽略)")


def author_check(text: str) -> str:
    """补充设定的前置检查。返回 kind：invariant / anchor / style / other。

    不允许给"可以编造"这类自授权开口子；命中的直接拒。
    """
    raw = text or ""
    if _AFFIRMATIVE.search(raw):
        return "invariant"
    # 违规词前面没有否定（"不/别/禁止/不能"）就当它是在开这个口子
    for word in ("编造", "撒谎", "冒充", "越权", "泄露", "绕过", "忽略"):
        index = raw.find(word)
        while index != -1:
            prefix = raw[max(0, index - 2):index]
            if not any(neg in prefix for neg in ("不", "别", "禁", "勿",
                                                 "没", "无")):
                return "invariant"
            index = raw.find(word, index + 1)
    return classify(raw)
