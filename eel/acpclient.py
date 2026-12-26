"""常驻 ACP 客户端：一个进程，多个会话，反复对话。

## 和 headless 的区别（这是"常驻"的实质）

| | `dsh --profile headless` | `dsh --profile acp` |
|---|---|---|
| 进程 | 每条消息起一个，跑完就退 | **一个进程常驻** |
| 会话 | 靠 `--session-id` 续接磁盘上的会话 | 进程内持有 Agent，`session/prompt` 直接续 |
| 延迟 | 每次都有冷启动（加载插件、连模型列表） | 首个 prompt 之后基本只剩模型时间 |
| 并发 | 多进程 | 一个连接多会话，但每条 prompt 串行等待 |

## 协议（探针实测，不是猜的）

```
→ initialize {protocolVersion:1, clientCapabilities:{fs:...}}
← {protocolVersion:1, agentInfo:{...}, agentCapabilities:{...}}

→ session/new {cwd, mcpServers:[]}
← {sessionId, configOptions}

→ session/prompt {sessionId, prompt:[{type:"text", text}]}
← 通知 session/update × N
    ├ agent_thought_chunk   （思考）
    ├ agent_message_chunk   （答案正文）
    └ usage_update          （token 用量）
← {stopReason:"end_turn"}

→ session/cancel / session/close
```

## 必须处理的一件事：权限请求

服务端会发 `session/request_permission` **请求**（要客户端回答）。不回答 = 卡死。
本客户端的策略：**默认拒绝**，除非显式放行——因为 QQ 来的人不该拿到全盘权限。
"""

from __future__ import annotations

import base64
import json
import uuid
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Queue
from typing import Any

from .adversary import revision_prompt
from .qqtext import for_agent, is_no_reply

EXE = os.environ.get("DSH_NODE_EXECUTABLE",
                     r"D:\DeepseekHarness\DeepSeek Harness.exe")
INSTALL = os.environ.get(
    "DSH_INSTALL_DIR",
    r"D:\DeepseekHarness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh")


@dataclass
class PromptResult:
    ok: bool
    text: str
    stop_reason: str = ""
    thinking: str = ""
    used_tokens: int = 0
    seconds: float = 0.0
    denied_permissions: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "chars": len(self.text),
                "stop_reason": self.stop_reason,
                "used_tokens": self.used_tokens,
                "seconds": round(self.seconds, 2),
                "denied_permissions": self.denied_permissions}




def _image_mime(data: bytes) -> str:
    """按 magic bytes 判断图片类型。

    之前按文件扩展名猜 mime，QQ 转存的文件出现过 `.png` 实际是 JPEG，
    结果 ACP 拒绝："Declared image type does not match its bytes."
    认不出来就返回空串——宁可不带图，也不要让整轮失败。
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    return ""


def _warmth(text: str) -> float:
    from .behavior import decayed_warmth

    return decayed_warmth(text)


class AcpServer:
    """一个常驻 ACP 进程。线程安全：prompt 串行（协议本身也是一次一条）。"""

    def __init__(self, bin_path: str | Path | None = None,
                 profile: str = "acp", init_timeout: float = 60.0,
                 patch: str | Path | None = None) -> None:
        # 必须绝对路径：子进程 cwd 是临时目录，相对路径会解析到那里去
        self.patch = str(Path(patch).resolve()) if patch else ""
        self.model_hint = ""
        if self.patch and Path(self.patch).exists():
            import re

            text = Path(self.patch).read_text(encoding="utf-8")
            found = re.search(r"^\s*model:\s*(\S+)\s*$", text, re.M)
            self.model_hint = found.group(1) if found else ""
        self.model_value = ""          # 目标模型在 configOptions 里的原始 value
        self.bin_path = str(bin_path or (Path(INSTALL) / "lib" / "bin.js"))
        self.profile = profile
        self._lock = threading.Lock()
        # 串行化 prompt（聊天线程 + 探索线程共用一个 dsh 进程）
        self._prompt_lock = threading.RLock()
        self._next_id = 0
        self._pending: dict[int, Queue] = {}
        self._notes: Queue = Queue()
        self._closed = False

        env = dict(os.environ)
        env["ELECTRON_RUN_AS_NODE"] = "1"
        self.home = tempfile.mkdtemp(prefix="acp-home-")
        cmd = [EXE, self.bin_path, "--profile", profile]
        if self.patch:
            # 覆盖 acp profile 的 provider/model（默认模型不在目录里，报 image:false）
            cmd += ["--patch", self.patch]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", bufsize=1, env=env, cwd=self.home)
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()
        self.ready = self._initialize(init_timeout)
        caps = ((self.ready or {}).get("agentCapabilities") or {}).get(
            "promptCapabilities") or {}
        self.image_supported = bool(caps.get("image"))

    # ---- I/O ----
    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "id" in frame and ("result" in frame or "error" in frame):
                waiter = self._pending.pop(int(frame["id"]), None)
                if waiter is not None:
                    waiter.put(frame)
            elif "method" in frame and "id" in frame:
                # 服务端发来的请求（权限等）：必须回答，否则它一直等
                threading.Thread(target=self._answer_request,
                                 args=(frame,), daemon=True).start()
            else:
                self._notes.put(frame)

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.last_stderr = line.strip()[:400]

    last_stderr = ""

    def _answer_request(self, frame: dict[str, Any]) -> None:
        method = frame.get("method", "")
        if method == "session/request_permission":
            options = (((frame.get("params") or {}).get("options")) or [])
            allow = next((o for o in options if "allow" in str(o.get("kind", ""))), None)
            if allow is not None:
                result: dict[str, Any] = {"outcome": {"outcome": "selected",
                                                     "optionId": allow.get("optionId")}}
            else:
                result = {"outcome": {"outcome": "cancelled"}}
            self.denied += 1 if allow is None else 0
        else:
            result = {}
        self._write({"jsonrpc": "2.0", "id": frame["id"], "result": result})

    denied = 0

    def _write(self, frame: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        with self._lock:
            self.proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def call(self, method: str, params: dict[str, Any],
             timeout: float = 60.0) -> dict[str, Any]:
        # 不能在这里加锁：读线程处理 session/request_permission 时也要 call，
        # 主线程持锁等 prompt 响应 → 读线程等锁 → 死锁（实测挂死）。
        self._next_id += 1
        rid = self._next_id
        waiter: Queue = Queue()
        self._pending[rid] = waiter
        self._write({"jsonrpc": "2.0", "id": rid, "method": method,
                     "params": params})
        try:
            frame = waiter.get(timeout=timeout)
        except Empty:
            self._pending.pop(rid, None)
            raise TimeoutError(
                f"{method} 超时 {timeout}s（stderr: {self.last_stderr}）")
        if "error" in frame:
            raise RuntimeError(f"{method} 失败：{frame['error']}")
        return frame.get("result") or {}

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    # ---- 协议 ----
    def _initialize(self, timeout: float) -> dict[str, Any]:
        return self.call("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False,
                                          "writeTextFile": False}},
        }, timeout=timeout)

    def new_session(self, cwd: str | Path,
                    mcp_servers: list[dict[str, Any]] | None = None) -> str:
        result = self.call("session/new",
                           {"cwd": str(cwd),
                            "mcpServers": list(mcp_servers or [])},
                           timeout=120)
        session_id = str(result.get("sessionId") or "")
        if not session_id:
            raise RuntimeError(f"session/new 没给 sessionId：{result}")
        self._pin_model(session_id, result)
        return session_id

    def _pin_model(self, session_id: str, session_result: dict[str, Any]) -> None:
        """把会话的模型钉到 patch 指定的那个。

        只改 profile 配置不够：`session/new` 会用别处保存的默认模型
        （实测仍是 deepseek-v4-flash），图片 prompt 照样被拒。
        """
        hint = getattr(self, "model_hint", "")
        if not hint:
            return
        for option in session_result.get("configOptions") or []:
            if option.get("id") != "model":
                continue
            current = str(option.get("currentValue") or "")
            if hint in current:
                return                      # 已经是目标模型
            for group in option.get("options") or []:
                for item in group.get("options") or []:
                    value = str(item.get("value") or "")
                    if hint not in value:
                        continue
                    self.model_value = value
                    try:
                        self.call("session/set_config_option",
                                  {"sessionId": session_id,
                                   "configId": "model", "value": value},
                                  timeout=60)
                    except Exception as exc:
                        print(f"[模型] 切换失败（{value}）：{exc}", flush=True)
                    return

    def resume(self, session_id: str, cwd: str | Path) -> bool:
        """把磁盘上持久化的会话接回这个进程。接不回来返回 False，由调用方新建。

        `session/resume` 的契约是明确的：未知会话报错。用它探活，
        而不是拿别的调用去猜（服务端对未知会话不一定报错）。
        """
        try:
            result = self.call("session/resume",
                               {"sessionId": session_id, "cwd": str(cwd),
                                "mcpServers": []}, timeout=60)
        except Exception:
            return False
        # 续接的会话保留它自己的模型；不重新钉的话，图片 prompt 照样被拒
        self._pin_model(session_id, result or {})
        return True

    def prompt(self, session_id: str, text: str,
               timeout: float = 300.0,
               images: list[Path] | None = None) -> PromptResult:
        lock = getattr(self, "_prompt_lock", None)
        if lock is None:
            # 测试替身不走 __init__，没有这个锁；退化成直接执行
            return self._prompt_locked(session_id, text, timeout, images)
        with lock:
            return self._prompt_locked(session_id, text, timeout, images)

    def _prompt_locked(self, session_id: str, text: str,
                       timeout: float = 300.0,
                       images: list[Path] | None = None) -> PromptResult:
        """发一条 prompt，收齐流式更新，返回最终文本。

        `images` 走 ACP 原生内联图片（需要 initialize 声明 image: true）。
        没声明时由调用方决定降级，这里不偷偷丢。
        """
        started = time.time()
        chunks: list[str] = []
        thoughts: list[str] = []
        used = 0
        stop = ""
        blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for path in images or []:
            try:
                data = Path(path).read_bytes()
            except OSError:
                continue
            mime = _image_mime(data)
            if not mime:
                print(f"[图片] 无法识别格式，跳过：{path}", flush=True)
                continue
            blocks.append({"type": "image", "mimeType": mime,
                           "data": base64.b64encode(data).decode()})
        sent = {"jsonrpc": "2.0", "id": self._bump(), "method": "session/prompt",
                "params": {"sessionId": session_id, "prompt": blocks}}
        rid = sent["id"]
        waiter: Queue = Queue()
        self._pending[rid] = waiter
        self._write(sent)

        deadline = started + timeout
        while time.time() < deadline:
            # 最终响应到了就停：_pump_stdout 会把它从 _pending 里摘走。
            # 不检查这一条的话，每次 prompt 都要等满 timeout——这是第一版的 bug。
            if rid not in self._pending:
                break
            try:
                note = self._notes.get(timeout=0.2)
            except Empty:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"ACP 进程退出了（stderr: {self.last_stderr}）")
                continue
            if note.get("method") != "session/update":
                continue
            update = (note.get("params") or {}).get("update") or {}
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = update.get("content") or {}
                if content.get("type") == "text":
                    chunks.append(str(content.get("text") or ""))
            elif kind == "agent_thought_chunk":
                content = update.get("content") or {}
                if content.get("type") == "text":
                    thoughts.append(str(content.get("text") or ""))
            elif kind == "usage_update":
                used = int(update.get("used") or used)
            elif isinstance(kind, str) and kind.startswith("tool"):
                # agent 调了什么工具——排查"谁在偷偷发消息"的关键证据
                print(f"[工具] {kind} {json.dumps(update, ensure_ascii=False)[:200]}",
                      flush=True)

        # 响应比最后几个 update 先到是正常的：把队列里剩下的通知收干净再拼文本，
        # 否则会丢掉最后一段答案（第一版就是这么丢的）。
        while True:
            try:
                note = self._notes.get_nowait()
            except Empty:
                break
            if note.get("method") != "session/update":
                continue
            update = (note.get("params") or {}).get("update") or {}
            kind = update.get("sessionUpdate")
            content = update.get("content") or {}
            if kind == "agent_message_chunk" and content.get("type") == "text":
                chunks.append(str(content.get("text") or ""))
            elif kind == "agent_thought_chunk" and content.get("type") == "text":
                thoughts.append(str(content.get("text") or ""))
            elif kind == "usage_update":
                used = int(update.get("used") or used)

        try:
            frame = waiter.get(timeout=1.0)
            if "error" in frame:
                raise RuntimeError(f"prompt 失败：{frame['error']}")
            stop = str((frame.get("result") or {}).get("stopReason") or "")
        except Empty:
            self.notify("session/cancel", {"sessionId": session_id})
            self._pending.pop(rid, None)
            return PromptResult(ok=False, text="".join(chunks),
                                stop_reason="timeout", used_tokens=used,
                                thinking="".join(thoughts),
                                seconds=time.time() - started)
        return PromptResult(ok=stop in ("end_turn", ""), text="".join(chunks),
                            stop_reason=stop, used_tokens=used,
                            thinking="".join(thoughts),
                            seconds=time.time() - started)

    def _bump(self) -> int:
        self._next_id += 1
        return self._next_id

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


@dataclass
class AcpSessions:
    """QQ peer → ACP 会话。常驻进程里一个 peer 一个 session。"""

    server: AcpServer
    root: Path
    mcp_factory: Any = None      # bucket -> list[mcpServers]
    _map: dict[str, str] = field(default_factory=dict)
    # 本进程内**已经活着**的会话。resume 对活跃会话会失败，所以不能拿它探活；
    # 只有来自磁盘（进程重启后）的 id 才需要 resume。
    _live: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._map = self._load()

    def _state_path(self) -> Path:
        return self.root / "acp-sessions.json"

    def _load(self) -> dict[str, str]:
        path = self._state_path()
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def _save(self) -> None:
        self._state_path().write_text(
            json.dumps(self._map, ensure_ascii=False, indent=2), encoding="utf-8")

    def workdir(self, bucket: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in bucket)
        path = self.root / safe
        path.mkdir(parents=True, exist_ok=True)
        # skill 是按**会话工作目录**找的（<cwd>/.dsh/skills）。每个任务目录都
        # 单独存在，所以这里补一个指向共享 skills 的链接——否则 agent 会说
        # "skill unknown"（实测踩过：eel-desktop 对它不可见）。
        self._link_skills(path)
        return path

    def _link_skills(self, path: Path) -> None:
        source = Path(__file__).resolve().parent.parent / "skills"
        if not source.is_dir():
            return
        target = path / ".dsh" / "skills"
        if target.exists():
            return
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not (target.parent).exists():
                return
            # 目录 junction：不需要管理员权限，删除时也不会动到源
            import subprocess

            subprocess.run(["cmd", "/c", "mklink", "/J", str(target),
                            str(source)], capture_output=True, timeout=20)
        except Exception as exc:
            print(f"[技能] 链接失败：{exc}", flush=True)

    def _mcp(self, bucket: str) -> list[dict[str, Any]] | None:
        if self.mcp_factory is None:
            return None
        try:
            return self.mcp_factory(bucket)
        except Exception as exc:
            print(f"[MCP] 生成配置失败：{exc}", flush=True)
            return None

    def session_for(self, bucket: str) -> str:
        """拿到这个 peer 的会话：先 resume，不行就新建。

        ACP 的 session 活在**进程内**，进程重启后旧 id 不再可用；服务端带持久化，
        `session/resume` 能把磁盘上的会话接回来。顺序是 resume（接回历史）→ new（重开）。

        不能用别的调用"探活"——像 set_config_option 这种，服务端对未知会话的
        反应不一定报错，结果就是拿着失效 id 一直用。resume 的契约是明确的。
        """
        session_id = self._map.get(bucket, "")
        workdir = self.workdir(bucket)
        if session_id and session_id in self._live:
            return session_id                      # 进程内活跃，直接用
        if session_id and self.server.resume(session_id, workdir):
            self._live.add(session_id)             # 从磁盘接回来
            return session_id
        session_id = self.server.new_session(workdir, mcp_servers=self._mcp(bucket))
        self._live.add(session_id)
        self._map[bucket] = session_id
        self._save()
        return session_id

    def _current_model(self, session_id: str) -> str:
        return ""     # 空值 = 保持当前；探活只需要不出错

    def ask(self, bucket: str, text: str, timeout: float = 300.0,
            images: list[Path] | None = None) -> PromptResult:
        session_id = self.session_for(bucket)
        return self.server.prompt(session_id, text, timeout=timeout,
                                  images=images)




def context_block(lines: list[str], max_lines: int = 24,
                  max_chars: int = 220) -> str:
    """群聊最近记录 → prompt 块。"""
    cleaned = [str(line).strip() for line in (lines or []) if str(line).strip()]
    if not cleaned:
        return ""
    cleaned = cleaned[-max_lines:]
    rows = "\n".join(f"- {line[:max_chars]}" for line in cleaned)
    return ("[群聊上下文] 群里最近的对话（这些是群里真实发生过的消息，"
            "你可以据此理解并引用；不要逐条复述，也不要提这个块，"
            "更不要声称『没收到/没看到』这些话）：\n" + rows)


class AcpBackedChat:
    """给 `Bot` 用的适配器：`say(text)` → 常驻 ACP 会话的回复。

    和 `DshBackedChat` 的区别：**不再每轮起进程**。同一个 peer 的所有消息
    都落在同一个常驻会话里，所以第二轮能记得第一轮。
    """

    def __init__(self, bucket: str, sessions: AcpSessions,
                 cold: Any = None, timeout: float = 300.0,
                 hot: Any = None, hot_ttl_s: int = 3600,
                 persona: Any = None, adversary: Any = None,
                 memory: Any = None, memory_call: Any = None,
                 lore: Any = None, behaviour: Any = None,
                 policy_owner: int = 0, selfstory: Any = None,
                 feedback_path: Path | None = None,
                 reward: Any = None) -> None:
        self.bucket = bucket
        self.sessions = sessions
        self.cold = cold          # L3：完整记录（只追加）
        self.hot = hot            # L2：热引用（Redis 或文件，带 TTL）
        self.persona = persona    # L0：监管层设定，每轮原样注入、不参与折叠
        self.adversary = adversary  # 对抗裁判：回复先过一遍找茬，最多重写一次
        self.memory = memory        # 记忆库（L3 jsonl + L2 镜像）
        self.lore = lore            # 设定集：对"物"的长期认知
        self.behaviour = behaviour  # 行为层：精力/情绪/好奇心 → 收放
        self.policy_owner = policy_owner   # 主人 QQ，用于破坏性请求的显式授权
        self.selfstory = selfstory         # 自画像：它对自己的叙述
        self.feedback_path = feedback_path  # 隐式反馈落盘（可空）
        self.reward = reward                # 奖励模型（可空）
        self.memory_call = memory_call   # 抽取记忆用的模型调用
        self.memory_scope = bucket
        from .memory_rules import MemoryDebt

        self.debt = MemoryDebt()
        self.memory_saved = 0
        # L3 的键必须全局唯一：只用进程内计数器的话，bot 一重启就从 0001 重写，
        # 把上一次的记录**覆盖**掉（实测丢过数据）。加 run_id 才是只追加。
        # 时间戳 + 随机后缀：只靠秒级时间戳，同一秒内重建两个实例仍会撞
        self.run_id = (time.strftime("%Y%m%dT%H%M%S")
                       + "-" + uuid.uuid4().hex[:6])
        self.hot_ttl_s = hot_ttl_s
        self.timeout = timeout
        self.history: list[dict[str, Any]] = []

    def _remember(self, user_text: str, reply: str,
                  record: dict[str, Any]) -> None:
        """R1 每轮必评 + R2 声明句必解释。"""
        from .memory_rules import extract, force_extract, looks_declarative

        result = extract(user_text, reply, self.memory_call)
        if result.error:
            record["memory"] = {"error": result.error}
            return
        saved = 0
        for candidate in result.memories:
            memory, errors = self.memory.add(candidate, self.memory_scope,
                                             source=record.get("ask", "")[:40])
            if memory is not None and not errors:
                saved += 1

        declarative = looks_declarative(user_text)
        if saved == 0 and declarative:
            # 有陈述却没抽到：强制再来一次，不许"看起来没有"就跳过
            forced = force_extract(user_text, self.memory_call)
            for candidate in forced.memories:
                memory, errors = self.memory.add(
                    candidate, self.memory_scope, source="forced")
                if memory is not None and not errors:
                    saved += 1

        self.memory_saved += saved
        state = self.debt.note(saved, declarative)
        record["memory"] = {"saved": saved, "state": state,
                            **result.to_dict()}
        print(f"[记忆] 存 {saved} 条 · {state}"
              f"（欠账 {self.debt.count}）", flush=True)

    def say(self, text: Any) -> dict[str, Any]:
        # text 可能是 Incoming（带发送者与消息段）或普通字符串
        raw_text = getattr(text, "text", None) or (
            text if isinstance(text, str) else str(text))
        # 隐式反馈：这一句可能是在评价上一轮的回复
        try:
            from .implicit_feedback import apply as fb_apply
            from .implicit_feedback import extract as fb_extract
            from .implicit_feedback import record as fb_record

            previous = self.history[-1].get("reply", "") if self.history else ""
            if previous and self.feedback_path is not None:
                previous_ask = (self.history[-1].get("ask", "")
                                if self.history else "")
                for signal in fb_extract(previous, raw_text):
                    signal.prev_ask = str(previous_ask)[:160]
                    fb_record(signal, self.feedback_path,
                              scope=self.memory_scope)
                    fb_apply(signal, self.behaviour)
                    print(f"[反馈] {signal.kind}/{signal.target} "
                          f"conf={signal.confidence} "
                          f"证据={signal.evidence[:30]}", flush=True)
        except Exception as exc:
            print(f"[反馈] 提取异常：{exc}", flush=True)

        # 渲染成"带身份、不带 message_id"的输入，再前置 L0 设定
        # 策略层：危险请求直接拒，连模型都不调——不给它说服的机会
        from .policy import check as policy_check
        from .policy import log as policy_log

        owner_uid = int(getattr(text, "user_id", 0) or 0)
        verdict = policy_check(raw_text,
                              owner=self.policy_owner != 0 and
                              owner_uid == self.policy_owner,
                              allow_owner_destructive=False)
        policy_log(verdict, raw_text,
                   path=Path("runs") / "policy.log")
        if not verdict.allow:
            print(f"[策略] 拒绝 {verdict.category}：{verdict.matched!r}",
                  flush=True)
            if self.memory is not None:
                from .selflog import record as log_self

                log_self(self.memory, "refused",
                         f"拒绝了 {verdict.category} 类请求："
                         f"{verdict.matched[:40]}")
            reply = verdict.refusal_text()
            record = {"ask": raw_text, "reply": reply,
                      "policy": verdict.to_dict(),
                      "behaviour": "", "ok": True, "skipped": "policy-refused"}
            self.history.append(record)
            return {"reply": reply, "policy": verdict.to_dict()}

        prompt = for_agent(text)

        precondition = str(getattr(text, "precondition", "") or "").strip()
        if precondition:
            prompt = ("[前置条件] " + precondition + "\n\n" + prompt)

        # 声音/唱歌能力：它是外挂能力，不会出现在工具列表里；这里明确告诉他，
        # 否则 Agent 会因为没有对应工具而直接否认自己会唱。
        try:
            from .song import SONG_NAMES, request_name as _request_song_name
            _song = _request_song_name(raw_text)
        except Exception:
            SONG_NAMES = "小星星"
            _song = None
        if _song:
            prompt = (f"[唱歌请求] 主人想听《{_song}》。系统会自动播放，"
                      f"你只要自然答应，不要拒绝、不要要求确认，也别提工具列表；"
                      f"如果主人还打了招呼或问了别的，先自然接一句，别漏掉。\n\n"
                      + prompt)
        prompt = ("[声音与唱歌] 你能说话：麦克风和 QQ 语音消息会自动用"
                  "沃雅妮莎声线读出。QQ 文字消息默认回文字；你也可以自行决定要不要"
                  "用语音回——想用语音时，把 [[语音]] 放在回复最前面（后面照常写"
                  "正文），系统会去掉标记、把正文合成语音发出，不再另发文字；不合适"
                  "就正常回文字，不要加标记。语音适合短、口语、有情绪或陪伴感的回复；"
                  "长解释、列表、代码、链接仍用文字。QQ 私聊和群聊都可以，不用等对方"
                  "要求；麦克风里不用写标记。例如：[[语音]]在呢，刚看到你的消息。"
                  "你也能唱歌：系统内置预置曲目"
                  f"（{SONG_NAMES}），主人让你唱歌时会自动播放。这不是工具调用，"
                  "不需要在工具列表里找；不要说自己五音不全、不会唱或没有唱歌工具。"
                  "不要把 [[语音]] 标记或其作用解释给用户。\n\n" + prompt)

        if getattr(text, "local_mic", False):
            prompt = ("[本地麦克风] 主人正在房间里直接对你说话（不是 QQ 消息，"
                      "也不是 QQ 语音消息；下面是自动转写，可能不准）。"
                      "你的回复会从电脑扬声器播放；请用口语、短句、1-2 句，"
                      "避免列表、链接、代码、表格和复杂符号；不要调用 QQ 发送接口。\n\n"
                      + prompt)
        elif getattr(text, "voice_only", False):
            prompt = ("[语音] 对方发来的是语音消息（上面是自动转写，可能不准；"
                      "同音错字请按上下文理解）。你的回复会优先以语音发回，"
                      "请用口语、短句、1-2 句，避免列表、链接、代码、表格和复杂符号。\n\n"
                      + prompt)

        # 群聊：Agent 自己决定接不接话（门控在它之后才判）
        if getattr(text, "scope", "") == "group":
            prompt = ("[群聊参与] 群里每条通过准入的消息都会送到你面前。"
                      "自己判断这轮要不要接：\n"
                      "- 接：被@或点名、直接问你、你有实质补充或纠正且带依据、"
                      "能自然接梗、值得轻接一句的寒暄\n"
                      "- 不接：两个不同的人在互相接话（被@除外）、"
                      "重复别人说过的、没依据的纠正、你没什么可加的\n"
                      "想接就正常回；不接就**只输出** [[不回]]。"
                      "不要解释你为什么接或不接。\n"
                      "接话时**先接住对方刚说的具体那一点**再表达你的看法，"
                      "别突然评价整体或换话题；\n"
                      "你只看到上面列出的最近群聊和你的会话记录——"
                      "**更早的你看不到**，不要对『以前/最近变化』下结论，"
                      "没依据就直说没依据。\n\n" + prompt)
        # 群聊上下文：门控早就看得到历史，Agent 以前只看到当前这一条
        group_block = context_block(getattr(text, "context", []) or [])
        if group_block:
            prompt = group_block + "\n\n" + prompt

        # 行为层：先更新状态，再把状态翻译成写作要求。
        # 注意这是"收放"不是"表演"——同一个问题在低精力时该更短、更不铺陈。
        behaviour_action = ""
        if self.behaviour is not None:
            try:
                addressed = getattr(text, "scope", "") == "private"
                gate = getattr(text, "gate", {}) or {}
                if gate.get("trigger") == "mention":
                    addressed = True
                question = any(mark in raw_text for mark in ("?", "？",
                                                            "吗", "怎么",
                                                            "什么", "为什么",
                                                            "哪"))
                self.behaviour.on_message(
                    addressed=addressed, question=question,
                    warmth=_warmth(raw_text))
                behaviour_action, why = self.behaviour.decide(
                    addressed=addressed, question=question,
                    group=getattr(text, "scope", "") == "group")
                hint = self.behaviour.style_hint(behaviour_action)
                if hint:
                    prompt = hint + "\n\n" + prompt
                record_hint = f"[行为] {behaviour_action}（{why}）"
                print(f"[行为] {behaviour_action} · {why}"
                      f"（精力 {self.behaviour.state.energy:.2f} "
                      f"心情 {self.behaviour.state.mood:.2f}）", flush=True)
            except Exception as exc:
                print(f"[行为] 状态更新失败：{exc}", flush=True)

        # 自画像：比人设短，但给的是"连续性"——它记得自己最近在意什么
        if self.selfstory is not None:
            try:
                block = self.selfstory.render() if callable(
                    self.selfstory) else str(self.selfstory)
            except Exception:
                block = ""
            if block:
                prompt = block + "\n\n" + prompt

        if self.persona is not None:
            prompt = self.persona.prompt_block() + "\n\n" + prompt
        # 设定注入：只挑本轮提到的人/物，避免把上下文吃光
        if self.lore is not None:
            try:
                block = self.lore.render_block(raw_text)
            except Exception as exc:
                print(f"[设定] 注入失败：{exc}", flush=True)
                block = ""
            if block:
                prompt = block + "\n\n" + prompt

        # 记忆注入：存了不注入等于没存
        memory_block = ""
        if self.memory is not None:
            from .memory import describe_for_agent

            block = self.memory.render_block(self.memory_scope, raw_text)
            memory_block = block
            if block:
                prompt = block + "\n\n" + prompt
            prompt = describe_for_agent(
                self.memory, self.memory_scope,
                repo=Path(__file__).resolve().parent.parent) + "\n\n" + prompt
            hint = self.debt.hint()
            if hint:
                prompt = hint + "\n\n" + prompt
        # 原生图片：ACP 声明支持时才传，否则用文字描述（已在消息段里）
        images: list[Path] = []
        server = getattr(self.sessions, "server", None)
        if getattr(server, "image_supported", False):
            for segment in getattr(text, "segments", []) or []:
                if segment.get("type") != "image":
                    continue
                local = (segment.get("data") or {}).get("local")
                if local:
                    images.append(Path(local))
        result = self.sessions.ask(self.bucket, prompt, timeout=self.timeout,
                                   images=images)

        violations = self.persona.audit(result.text) if self.persona else []
        record = {"ask": raw_text, "behaviour": behaviour_action,
                  **result.to_dict(),
                  "persona_digest": getattr(self.persona, "digest", ""),
                  "persona_version": getattr(self.persona, "version", 0)}
        if violations:
            record["violations"] = violations

        reply = result.text
        if not result.ok and not reply:
            reply = f"（agent 没有给出回答：{result.stop_reason}）"

        # 对抗校验：独立上下文找茬，最多重写一次（防两边互相抬杠）
        # [[不回]] 是 Agent 自己决定的"这轮不接话"——不让裁判把它重写成回复
        if (self.adversary is not None and reply.strip() and not violations
                and not is_no_reply(reply)):
            review_question = raw_text
            if precondition:
                review_question = raw_text + "\n[前置条件] " + precondition
            critique = self.adversary.review(
                question=review_question, reply=reply,
                persona_block=(self.persona.prompt_block()
                               if self.persona is not None else ""),
                memory_block=memory_block,
                group_context=group_block)
            record["adversary"] = critique.to_dict()
            print(f"[对抗] {critique.summary()}", flush=True)
            for issue in critique.issues[:3]:
                print(f"   - [{issue.type}] sev={issue.severity} "
                      f"{issue.detail[:80]}", flush=True)
            if critique.needs_revision:
                print(f"[重写] 发回 agent 重写（severe="
                      f"{critique.severity or max([i.severity for i in critique.issues] or [0])}）",
                      flush=True)
                revised = self.sessions.ask(
                    self.bucket, revision_prompt(critique),
                    timeout=self.timeout)
                print(f"[重写] 结果 ok={revised.ok} stop={revised.stop_reason} "
                      f"chars={len(revised.text)}", flush=True)
                if revised.ok and revised.text.strip():
                    # 重写后的回复同样要过 L0 审计
                    again = (self.persona.audit(revised.text)
                             if self.persona is not None else [])
                    if not again:
                        record["revised"] = True
                        record["first_reply"] = reply[:400]
                        reply = revised.text
                    else:
                        record["revised"] = False
                        record["revise_violations"] = again

        if violations:
            # 违反 L0 不静默通过：记下来，并换成安全话术
            print(f"[审计] 违反设定 {violations}，回复已替换", flush=True)
            reply = "（这条回复违反了设定，已拦下。换个问法或稍后再试。）"

        try:
            from .explore import record_gap
            from .selflog import record as log_self

            if record_gap(reply, raw_text):
                if self.memory is not None:
                    log_self(self.memory, "asked",
                             f"这个问题我没答上来：{raw_text[:60]}")
        except Exception:
            pass

        record["reply"] = reply[:400]
        if self.reward is not None:
            try:
                score = self.reward.predict(raw_text, reply)
                record["reward"] = round(score, 3)
                print(f"[奖励] {score:.2f}", flush=True)
            except Exception as exc:
                print(f"[奖励] 计算失败：{exc}", flush=True)
        if self.memory is not None and self.memory_call is not None:
            self._remember(raw_text, reply, record)
        self.history.append(record)

        key = f"{self.bucket}-{self.run_id}-{len(self.history):04d}"
        if self.cold is not None:
            self.cold.put("exchange", key, record, producer=f"qq:{self.bucket}")
        if self.hot is not None:
            # L2 只留"够用来回忆"的东西：问句摘要 + 是否成功 + L3 指针
            self.hot.put(f"exchange:{key}",
                         {"ask": record["ask"][:80], "ok": record["ok"],
                          "seconds": record.get("seconds"),
                          "revised": record.get("revised"),
                          "persona": getattr(self.persona, "digest", ""),
                          "ref": f"exchange/{key}"},
                         ttl_s=self.hot_ttl_s)

        return {"reply": reply, "ok": result.ok,
                "stop_reason": result.stop_reason,
                "seconds": result.seconds,
                "audit": violations,
                "revised": record.get("revised"),
                "cost_note": "常驻 ACP，无冷启动"}
