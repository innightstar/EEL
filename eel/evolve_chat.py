"""把"自进化"接到对话通道：`/evolve <目标>`。

## 一次进化会发生什么

```
用户：/evolve 让 token 估算也覆盖中文标点
   ↓
建副本（runs/evolve/stage-<id>/eel-replica，不含 runs/ 与 __pycache__）
   ↓
给 agent 开一个**新 ACP 会话**，cwd = 副本；只告诉它目标与禁区
   ↓
agent 用工具改文件（它不碰活仓库）
   ↓
边界检查：改了禁区（persona/evolve.py）或越界路径 → 整份作废
   ↓
跑测试：不全绿 → 不落地，副本留着
   ↓
全绿 → 拷回活仓库 + git commit + 记账本
```

## 为什么给它开会话而不是复用

复用同一个会话会让"聊天上下文"和"改代码任务"互相污染，
而且 agent 会带着前面的对话偏见去改架构。新会话、只给目标，更干净。

## 返回值

一句话结论（改了哪些文件 / 测试过没过 / commit 号），不贴测试全文——
聊天窗口里没人想看 800 行输出。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .evolve import Evolver, FORBIDDEN, Proposal, summarise

COMMAND = "/evolve"


def _plain(text: Any) -> str:
    if isinstance(text, str):
        return text
    body = getattr(text, "text", None)
    return str(body if body is not None else text)

TASK = """你要修改一个 Python 项目（当前目录就是项目根）。

目标：{goal}

规则（违反会导致整份改动作废）：
1. **只能**修改 {allowed} 这些范围。
2. **绝对不许**碰：{forbidden}
   —— 那是这个项目的宪法（设定层）和进化闸门本身。
3. 改动要小、要能自圆其说；不要重构无关代码。
4. 不要自己 commit，也不要改 .git。
5. 完成后，用一句话说明你改了什么、为什么这么改。

现在开始。"""


@dataclass
class EvolveBridge:
    evolver: Evolver
    server: Any                       # AcpServer（用来开新会话）
    timeout: float = 900.0

    def matches(self, text: Any) -> bool:
        return _plain(text).strip().startswith(COMMAND)

    def say(self, text: str) -> dict[str, Any]:
        goal = _plain(text).strip()[len(COMMAND):].strip()
        if not goal:
            return {"reply": "用法：`/evolve <要改什么>`。例："
                             "`/evolve 让 token 估算支持中文标点`",
                    "ok": False}

        proposal = self.evolver.begin(goal)
        print(f"[进化] 副本 {proposal.stage}  目标：{goal}", flush=True)

        prompt = TASK.format(goal=goal,
                             allowed="、".join(("eel/", "scripts/", "tests/",
                                                "docs/", "reports/")),
                             forbidden="、".join(FORBIDDEN))
        try:
            session_id = self.server.new_session(proposal.stage)
            result = self.server.prompt(session_id, prompt, timeout=self.timeout)
        except Exception as exc:                     # 起不来就只报告，不动仓库
            proposal.reason = f"agent 执行失败：{exc}"
            proposal.allowed = False
            self.evolver._log(proposal, note="未落地：agent 失败")
            return {"reply": f"进化没跑起来：{exc}", "ok": False, "proposal":
                    proposal.to_dict()}

        proposal = self.evolver.review(proposal)
        if proposal.allowed:
            print("[进化] 边界检查通过，跑测试…", flush=True)
            proposal = self.evolver.validate(proposal)
            if proposal.tests_ok:
                print("[进化] 测试全绿，落地", flush=True)
                proposal = self.evolver.land(proposal)
            else:
                print("[进化] 测试未通过，不落地", flush=True)
                self.evolver._log(proposal, note="未落地：测试未通过")

        summary = summarise(proposal)
        agent_note = (result.text or "").strip()[:200] if result else ""
        reply = summary
        if agent_note:
            reply += f"\n\n它自己的说明：{agent_note}"
        return {"reply": reply, "ok": proposal.landed,
                "proposal": proposal.to_dict()}
