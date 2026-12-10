"""把 DSH 的 headless 模式当成"大脑"，QQ 当"嘴"。

## 为什么不用本地 ChatSession 独自跑

本地 `ChatSession` 只有一个模型调用，没有工具、没有沙箱、没有 subagent。
`dsh --profile headless` 跑的是**完整的 DSH agent**：同样的工具、同样的安全策略。
所以要 EEL+DSH+QQ，桥必须调 DSH，而不是自己拼 prompt。

## 三条被文档钉死的约束（不是我猜的）

1. **续接要求同一个 cwd**：`--session-id` 采纳既有会话时会比对记录的 cwd，
   不一致直接拒绝。所以每个 peer 必须有自己**固定**的工作目录。
2. **未知 session id 会失败**：不能预先编造 id，必须先用一次运行拿到
   `session` 事件里的 `sessionId`，再存起来复用。
3. **成功要两个条件同时成立**：进程 exit 0 **且** `final.reason.kind == 'completed'`。
   只看 exit code 会把"跑了但没完成"当成成功。

## EEL 在这一层记什么

DSH 会话自己有上下文与压缩；EEL **不重复存对话历史**，只记**这次交换的可追溯记录**
（谁问的、DSH 的 session id、用时、成败、回复指纹）到 L3。
这样既能回答"这个人上次问过什么"，又不会和 DSH 的记忆打架。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .qqtext import for_agent

DEFAULT_EXE = os.environ.get("DSH_NODE_EXECUTABLE",
                             r"D:\DeepseekHarness\DeepSeek Harness.exe")
DEFAULT_INSTALL = os.environ.get(
    "DSH_INSTALL_DIR",
    r"D:\DeepseekHarness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh")


@dataclass
class DshResult:
    ok: bool
    reply: str
    session_id: str = ""
    reason: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    stderr: str = ""
    seconds: float = 0.0
    exit_code: int = -1

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "session_id": self.session_id,
                "reason": self.reason, "exit_code": self.exit_code,
                "seconds": round(self.seconds, 2),
                "reply_chars": len(self.reply)}


def parse_events(stdout: str) -> tuple[list[dict[str, Any]], str, str, str]:
    """解析 NDJSON：返回 (事件, sessionId, final 文本, final reason)。"""
    events: list[dict[str, Any]] = []
    session_id = ""
    text = ""
    reason = ""
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue                    # 非 JSON 行（诊断混进来）忽略，不猜
        if not isinstance(event, dict) or "type" not in event:
            continue
        events.append(event)
        if event["type"] == "session":
            session_id = str(event.get("sessionId") or session_id)
        elif event["type"] == "final":
            session_id = str(event.get("sessionId") or session_id)
            text = str(event.get("text") or text)
            raw = event.get("reason")
            if isinstance(raw, dict):
                reason = str(raw.get("kind") or "")
            elif raw:
                reason = str(raw)
    return events, session_id, text, reason


@dataclass
class DshRunner:
    exe: str = DEFAULT_EXE
    install_dir: str = DEFAULT_INSTALL
    profile: str = "headless"
    timeout: int = 240
    permission_mode: str = ""
    approval_policy: str = "never"
    extra_args: tuple[str, ...] = ()

    @property
    def bin_path(self) -> Path:
        return Path(self.install_dir) / "lib" / "bin.js"

    def build_command(self, task: str, session_id: str = "") -> list[str]:
        args = [str(self.exe), str(self.bin_path),
                "--profile", self.profile, "--json"]
        if session_id:
            args += ["--session-id", session_id]
        if self.permission_mode:
            args += ["--permission-mode", self.permission_mode]
        if self.approval_policy:
            args += ["--approval-policy", self.approval_policy]
        args += list(self.extra_args)
        args.append(task)
        return args

    def run(self, task: str, *, cwd: str | Path,
            session_id: str = "") -> DshResult:
        cwd = str(cwd)
        env = dict(os.environ)
        env["ELECTRON_RUN_AS_NODE"] = "1"
        started = time.time()
        try:
            proc = subprocess.run(self.build_command(task, session_id),
                                  capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=self.timeout, cwd=cwd, env=env)
        except subprocess.TimeoutExpired as exc:
            return DshResult(ok=False, reply="",
                             reason=f"超时（{self.timeout}s）",
                             stderr=str(exc.stderr or ""),
                             seconds=time.time() - started)
        except FileNotFoundError as exc:
            return DshResult(ok=False, reply="",
                             reason=f"起不来：{exc}",
                             seconds=time.time() - started)

        events, sid, text, reason = parse_events(proc.stdout or "")
        ok = proc.returncode == 0 and reason in ("completed", "")
        return DshResult(ok=ok, reply=text, session_id=sid or session_id,
                         reason=reason or ("completed" if ok else "no-final"),
                         events=events, stderr=(proc.stderr or "")[-2000:],
                         seconds=time.time() - started,
                         exit_code=proc.returncode)


class PeerSessions:
    """每个 peer 一个固定 cwd + 一个 DSH 会话 id（持久化在磁盘）。

    固定 cwd 是硬要求：DSH 采纳会话时比对 cwd，不一致就拒绝。
    """

    def __init__(self, root: str | Path, runner: DshRunner) -> None:
        self.root = Path(root)
        self.runner = runner
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, bucket: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in bucket)
        path = self.root / safe
        path.mkdir(parents=True, exist_ok=True)
        return path

    def state_path(self, bucket: str) -> Path:
        return self._dir(bucket) / "session.json"

    def state(self, bucket: str) -> dict[str, Any]:
        path = self.state_path(bucket)
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def save_state(self, bucket: str, state: dict[str, Any]) -> None:
        self.state_path(bucket).write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def ask(self, bucket: str, text: str) -> DshResult:
        state = self.state(bucket)
        session_id = str(state.get("session_id") or "")
        result = self.runner.run(text, cwd=self._dir(bucket),
                                 session_id=session_id)
        # 失败时不要把 id 写坏：只有拿到 id 才更新
        if result.session_id and result.session_id != session_id:
            state["session_id"] = result.session_id
            state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self.save_state(bucket, state)
        return result


class DshBackedChat:
    """给 `Bot` 用的适配器：`say(text)` → DSH 回复，同时把记录写进 EEL 的 L3。"""

    def __init__(self, bucket: str, sessions: PeerSessions,
                 cold: Any = None) -> None:
        self.bucket = bucket
        self.sessions = sessions
        self.cold = cold
        self.history: list[dict[str, Any]] = []

    def say(self, text: Any) -> dict[str, Any]:
        raw_text = getattr(text, "text", None) or (
            text if isinstance(text, str) else str(text))
        result = self.sessions.ask(self.bucket, for_agent(text))
        record = {"ask": raw_text, **result.to_dict()}
        self.history.append(record)
        if self.cold is not None:
            self.cold.put("exchange", f"{self.bucket}-{len(self.history):04d}",
                          record, producer=f"qq:{self.bucket}")
        return {"reply": result.reply or ("（DSH 没有给出回答：%s）" % result.reason),
                "ok": result.ok, "session_id": result.session_id,
                "reason": result.reason, "seconds": result.seconds,
                "cost_note": "DSH 完整 agent 运行，不是单次模型调用"}
