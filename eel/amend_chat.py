"""把 `/amend` 接到对话：监管层开放，但走修正案闸门。

与 `/evolve` 的区别：

| | `/evolve` | `/amend` |
|---|---|---|
| 能改什么 | 代码/测试/文档（白名单） | **只能改设定层** |
| 闸门 | 测试全绿 | 只增不减 + 两位裁判 + 冷却期 |
| 回退 | git revert | 自动快照 + `persona-vN` tag + 一条命令 |
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .amend import AMENDABLE, AmendGate

COMMAND = "/amend"


def _plain(text: Any) -> str:
    """Bot 现在传 Incoming（带发送者与消息段），这里只要正文。"""
    if isinstance(text, str):
        return text
    body = getattr(text, "text", None)
    return str(body if body is not None else text)

TASK = """你要修改这个 AI 系统的**设定层**（宪法）。

目标：{goal}

要改的文件：{target}

规则（违反会被自动拒绝）：
1. `invariants`（不变量）和 `banned`（禁用词）**只能增加，不能删除或改写**。
   想削弱任何一条约束都会被闸门拒掉。
2. `version` 必须恰好 +1。
3. 改完后用一句话说明：你为什么改、这次改是加强还是收紧约束。

不要自己 commit。改完就停。"""


@dataclass
class AmendBridge:
    gate: AmendGate
    server: Any
    repo: Path
    timeout: float = 600.0

    def matches(self, text: Any) -> bool:
        return _plain(text).strip().startswith(COMMAND)

    def say(self, text: str) -> dict[str, Any]:
        reason = _plain(text).strip()[len(COMMAND):].strip()
        if not reason:
            return {"reply": "用法：`/amend <为什么改>`。"
                             "只能改设定层，且不变量只能加不能减。", "ok": False}

        target = self.repo / AMENDABLE[0]
        before = target.read_text(encoding="utf-8")

        # 让 agent 在**副本**里改，不直接碰活仓库
        import shutil
        import tempfile

        staging = Path(tempfile.mkdtemp(prefix="amend-")) / AMENDABLE[0]
        staging.parent.mkdir(parents=True, exist_ok=True)
        staging.write_text(before, encoding="utf-8")

        prompt = TASK.format(goal=reason, target=str(staging))
        try:
            sid = self.server.new_session(staging.parent)
            result = self.server.prompt(sid, prompt, timeout=self.timeout)
        except Exception as exc:
            return {"reply": f"修正案没跑起来：{exc}", "ok": False}

        try:
            after = staging.read_text(encoding="utf-8")
        except OSError:
            return {"reply": "agent 没写出设定文件", "ok": False}

        if after.strip() == before.strip():
            return {"reply": "设定没变（agent 没有实际修改）", "ok": False}

        outcome = self.gate.apply(after, reason=reason, old_text=before)
        shutil.rmtree(staging.parent.parent, ignore_errors=True)

        if outcome.applied:
            reply = (f"修正案通过：{outcome.from_digest} → {outcome.to_digest}，"
                     f"已提交 {outcome.commit}（tag {outcome.tag}）。\n"
                     f"回退：`/revert` 或 `git checkout {outcome.tag}~1`")
        else:
            reply = "修正案被拒：\n- " + "\n- ".join(outcome.blockers)
        note = (result.text or "").strip()[:160]
        if note:
            reply += f"\n\n它自己的说明：{note}"
        return {"reply": reply, "ok": outcome.applied,
                "amend": {"applied": outcome.applied,
                          "blockers": outcome.blockers,
                          "commit": outcome.commit, "tag": outcome.tag,
                          "reviews": outcome.reviews}}


@dataclass
class RevertBridge:
    gate: AmendGate

    def matches(self, text: Any) -> bool:
        return _plain(text).strip().startswith("/revert")

    def say(self, text: str) -> dict[str, Any]:
        commit = self.gate.revert(reason="对话中回退修正案")
        ok = bool(commit) and "找不到" not in commit
        return {"reply": (f"已回退到上一个设定，commit {commit}" if ok
                          else f"回退失败：{commit}"), "ok": ok}
