"""OneBot v11 适配器：把 EEL 的分级记忆会话接到 QQ（或任何 OneBot 实现）。

## 为什么是 OneBot

QQ 本身没有公开的 bot API。社区的标准做法是装一个**桥**（NapCat / LLOneBot /
go-cqhttp），把已登录的 QQ 客户端暴露成 **OneBot v11** 协议——HTTP 接收事件、
HTTP 调接口发消息。所以「接入 QQ」= 「实现一个 OneBot 客户端」，桥的选择可以换。

本机现在**没有装桥**（只有 QQ 客户端本体），所以这个模块是照着协议写的，
用假服务端验证；装上 NapCat 后把 `base_url` 指过去即可。

## 协议要点（v11）

| 方向 | 形态 |
|---|---|
| 桥 → 我们 | `POST /`，body 是事件 JSON（`post_type=message`） |
| 我们 → 桥 | `POST <base>/send_private_msg` 或 `/send_group_msg`，body `{user_id|group_id, message}` |

鉴权：`Authorization: Bearer <token>`（NapCat 配置里那个 token）。

## 三条必须做的事

1. **去重**：桥可能重发同一 `message_id`；重复回复在群里很难看。
2. **别理自己**：`self_id` 发的消息要忽略，否则会自问自答。
3. **失败要吭声**：发不出去时把原因记下来，而不是静默丢消息。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .allowlist import AllowList
from .qqtext import is_no_reply
from .song import song_for_request
from .voice import take_voice_marker

PRIVATE = "private"
GROUP = "group"


@dataclass
class Incoming:
    """一条进来的消息。"""

    scope: str                      # private / group
    peer_id: int                    # user_id 或 group_id
    user_id: int
    text: str
    message_id: int | str = ""
    self_id: int = 0
    raw: dict[str, Any] = field(default_factory=dict)
    # 谁发的：群名片优先，其次昵称。没有它就分不清群里是谁在说话。
    sender_name: str = ""
    segments: list[dict[str, Any]] = field(default_factory=list)
    gate: dict[str, Any] = field(default_factory=dict)
    # 群聊最近几句（由桥从 Gate.history 取出）：门控看得到、会话 Agent 也要看得到
    context: list[str] = field(default_factory=list)
    voice_only: bool = False        # 只含语音（无正文/图片）：读到了就回语音
    local_mic: bool = False         # 来自房间麦克风（本地对话，不是 QQ）
    precondition: str = ""          # 补回旧消息时给 Agent 的内部前置条件

    @property
    def is_self(self) -> bool:
        return bool(self.self_id) and self.user_id == self.self_id


def parse_event(event: dict[str, Any]) -> Incoming | None:
    """解析 OneBot 事件。不是消息事件就返回 None（心跳等要静默忽略）。"""
    if event.get("post_type") != "message":
        return None
    scope = event.get("message_type")
    if scope not in (PRIVATE, GROUP):
        return None
    peer = event.get("group_id") if scope == GROUP else event.get("user_id")
    if peer is None:
        return None
    text = event.get("raw_message")
    if text is None:
        text = _flatten(event.get("message"))
    sender = event.get("sender") or {}
    sender_name = str(sender.get("card") or sender.get("nickname") or "").strip()
    message = event.get("message")
    segments = [seg for seg in message if isinstance(seg, dict)] \
        if isinstance(message, list) else []
    return Incoming(scope=scope, peer_id=int(peer),
                    user_id=int(event.get("user_id") or 0),
                    text=str(text or "").strip(),
                    message_id=event.get("message_id", ""),
                    self_id=int(event.get("self_id") or 0),
                    raw=event, sender_name=sender_name, segments=segments,
                    precondition=str(
                        event.get("eel_precondition") or "").strip())


def _flatten(message: Any) -> str:
    """把 CQ 码数组拍平成文本（只取 text 段，其它段忽略）。"""
    if isinstance(message, str):
        return message
    if not isinstance(message, list):
        return ""
    parts = []
    for seg in message:
        if isinstance(seg, dict) and seg.get("type") == "text":
            parts.append(str((seg.get("data") or {}).get("text") or ""))
    return "".join(parts)


@dataclass
class OneBotClient:
    base_url: str = "http://127.0.0.1:3000"
    token: str = ""
    timeout: float = 10.0

    def _post(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url.rstrip('/')}/{action}"
        data = json.dumps(payload, ensure_ascii=False).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("content-type", "application/json")
        if self.token:
            req.add_header("authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"OneBot {action} 失败：HTTP {exc.code} "
                f"{exc.read()[:120].decode('utf-8', 'replace')}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(f"OneBot 连不上 {url}：{exc}") from exc

    def login_info(self) -> dict[str, Any]:
        return self._post("get_login_info", {})

    def recent_self_texts(self, incoming: Incoming, count: int = 5) -> list[str]:
        """最近几条**自己发的**消息文本。

        用途：发送前查重。如果 agent 已经自己用 API 发过同样一句，
        这里能看到，就不会再发一遍。
        """
        action = ("get_group_msg_history" if incoming.scope == GROUP
                  else "get_friend_msg_history")
        key = "group_id" if incoming.scope == GROUP else "user_id"
        try:
            result = self._post(action, {key: incoming.peer_id, "count": count})
        except Exception:
            return []
        messages = ((result.get("data") or {}).get("messages") or [])
        texts = []
        for msg in messages:
            sender = (msg.get("sender") or {})
            if str(sender.get("user_id")) != str(incoming.self_id):
                continue
            body = msg.get("message")
            if isinstance(body, list):
                body = "".join(str((seg.get("data") or {}).get("text") or "")
                               for seg in body if isinstance(seg, dict)
                               and seg.get("type") == "text")
            texts.append(str(body or "").strip())
        return texts

    def send(self, incoming: Incoming, text: str) -> dict[str, Any]:
        action = "send_group_msg" if incoming.scope == GROUP else "send_private_msg"
        key = "group_id" if incoming.scope == GROUP else "user_id"
        return self._post(action, {key: incoming.peer_id, "message": text})

    def send_segments(self, incoming: Incoming,
                      segments: list[dict[str, Any]]) -> dict[str, Any]:
        action = "send_group_msg" if incoming.scope == GROUP else "send_private_msg"
        key = "group_id" if incoming.scope == GROUP else "user_id"
        return self._post(action, {key: incoming.peer_id, "message": segments})

    def get_record(self, file: str, out_format: str = "wav") -> dict[str, Any]:
        """让 NapCat 把语音（silk）转成 wav；返回完整响应（data.file 是本地路径）。"""
        return self._post("get_record", {"file": file,
                                         "out_format": out_format})


@dataclass
class Bot:
    """把 OneBot 事件接到分级记忆会话上。

    `session_for(peer_id)` 决定"一个人/一个群"对应哪个会话——同一 peer 复用同一
    `ChatSession`，所以 L1 的最近上下文是连续的，L3 也是同一份。
    """

    client: OneBotClient
    session_for: Callable[[Incoming], Any]
    allowlist: AllowList = field(default_factory=AllowList)   # 空 = 全拒
    notify_denied: bool = False        # 默认静默：回"无权限"会暴露 bot、可能引发循环
    # 发送策略：
    #   never  —— 桥不发（agent 自己会发时用这个，避免重复）
    #   auto   —— 只在"最近历史里没有这句"时发（保证有且仅有一条）
    #   always —— 桥总是发（默认老行为）
    send_mode: str = "auto"
    media_dir: Path | None = None    # 图片/文件落到这里，agent 才能本地读取
    vision_config: Any = None         # 配了视觉端点就把图片转成描述
    gate: Any = None                  # 群聊门控：判断要不要回应
    gate_log: Path | None = None       # 事后门控的判定记录（训练标签）
    ticker: Any = None                # 主动开口的调度器（默认无）
    speech: Any = None                # 本地语音引擎（入站转写 + 出站合成）
    voice_reply: bool = True          # 收到纯语音时把回复合成语音发回
    voice_max_chars: int = 160        # 语音回复最长字数，超过改发文本
    wal: Any = None                    # NapCat→Agent 的增量灾备（未完成消息）
    seen: set[str] = field(default_factory=set)
    handled: int = 0
    skipped: int = 0
    denied: int = 0
    sent_calls: int = 0
    duplicates: int = 0
    errors: list[str] = field(default_factory=list)
    skipped_texts: list[str] = field(default_factory=list)

    @staticmethod
    def _wal_key(event: dict[str, Any]) -> str:
        if event.get("post_type") != "message":
            return ""
        kind = event.get("message_type") or ""
        peer = event.get("group_id") if kind == "group" else event.get("user_id")
        mid = event.get("message_id")
        if not kind or peer is None or mid is None:
            return ""
        return f"{kind}:{peer}:{mid}"

    def handle(self, event: dict[str, Any], *, replay: bool = False) -> dict[str, Any]:
        """入口：先落一份未完成备份，Agent 记忆落盘后再清掉。"""
        journal = (self.wal is not None and not replay
                   and event.get("post_type") == "message"
                   and str(event.get("user_id")) != str(event.get("self_id")))
        key = self._wal_key(event) if (journal or replay) else ""
        if journal and key:
            self.wal.append(key, event)
        result = self._handle(event)
        if (journal or replay) and self.wal is not None and key:
            reply = str(result.get("reply", ""))
            # 只有真正处理完才算落盘：失败/内部错误保留备份，留待重启重试
            if result.get("ok") and "内部错误" not in reply:
                self.wal.ack(key)
        return result

    def _handle(self, event: dict[str, Any]) -> dict[str, Any]:
        incoming = parse_event(event)
        if incoming is None:
            self.skipped += 1
            return {"ok": True, "skipped": "not a message event"}
        if incoming.is_self:
            self.skipped += 1
            return {"ok": True, "skipped": "self message"}

        # 白名单在去重之前判：被拒的消息不进 seen（否则会慢慢攒满），也不建会话
        allowed, reason = self.allowlist.allows(incoming)
        if not allowed:
            self.denied += 1
            if self.notify_denied:
                try:
                    self.client.send(incoming, "（未授权）")
                except Exception as exc:
                    self.errors.append(f"拒绝提示发送失败：{exc}")
            return {"ok": True, "skipped": "not allowed", "reason": reason}
        key = f"{incoming.scope}:{incoming.peer_id}:{incoming.message_id}"
        if key in self.seen:
            self.skipped += 1
            return {"ok": True, "skipped": "duplicate"}
        self.seen.add(key)
        if any(isinstance(seg, dict) and seg.get("type") == "record"
               for seg in incoming.segments):
            self._prepare_voice(incoming)
        if not incoming.text:
            self.skipped += 1
            return {"ok": True, "skipped": "empty text"}
        print(f"[收到] {incoming.scope} {incoming.peer_id} "
              f"mid={incoming.message_id} len={len(incoming.text)}", flush=True)

        if self.ticker is not None and incoming.scope == "group":
            # 有人说话 = 群里不安静，主动开口要等安静下来
            self.ticker.note_activity(f"group-{incoming.peer_id}")

        # 群聊：每条**通过准入**的消息都投给 Agent。
        # 门控不再前置拦截——先拦的话 Agent 看不到被拦的消息，
        # 既丢上下文，也永远学不会"什么时候不该说话"。
        if self.gate is not None and incoming.scope == "group":
            _gate_text = (f"[语音] {incoming.text}"
                          if incoming.voice_only else incoming.text)
            self.gate.remember(f"{incoming.sender_name}：{_gate_text}")
            incoming.context = self.gate.recent_context(limit=24)

        if self.media_dir is not None:
            self._cache_media(incoming)
            self._describe_media(incoming)
        session = self.session_for(incoming)
        policy_info = None
        try:
            # 传整个 Incoming：会话才知道谁发的、带没带图
            out = session.say(incoming)
            reply = out["reply"] if isinstance(out, dict) else str(out)
            # 策略判定透传：外部否则只能从文案猜"是拒绝还是没听懂"
            policy_info = out.get("policy") if isinstance(out, dict) else None
        except Exception as exc:              # 会话语义崩了，不能把 QQ 那边堵死
            import traceback

            self.errors.append(f"{type(exc).__name__}: {exc}")
            # 不打印就查不到问题——只在内存里记一笔等于没记
            print(f"[异常] 会话处理失败：{type(exc).__name__}: {exc}",
                  flush=True)
            traceback.print_exc()
            reply = "（内部错误，已记录）"

        # Agent 可以在 QQ 文字回复最前面加 [[语音]] 主动选择语音回复；
        # 标记只控制投递形态，永远不发给用户。
        reply, wants_voice = take_voice_marker(str(reply or ""))

        # 事后门控：Agent 先看到全部消息、先自己决定说不说；
        # 门控再判一次并记成标签（Agent 的 [[不回]] 优先，不发送）
        _text = str(reply or "").strip()
        agent_skipped = is_no_reply(_text)
        if self.gate is not None and incoming.scope == "group":
            decision = self.gate.decide(incoming)
            incoming.gate = decision.to_dict()
            self._record_gate(incoming, _text, agent_skipped, decision)
            if agent_skipped:
                print(f"[门控] Agent 不接话（[[不回]]）"
                      f" | 门控判断 respond={decision.respond} "
                      f"role={decision.role}", flush=True)
                self.skipped_texts.append(incoming.text)
                return {"ok": True, "reply": "",
                        "skipped": "no-reply",
                        "agent_choice": "no-reply",
                        "gate": decision.to_dict()}
            # Agent 的决定是最终决定：门控只产标签，不再 veto。
            # 否则 Agent 的选择从不生效，就永远学不会"什么时候不说话"。
            if decision.respond:
                print(f"[门控] 参与 role={decision.role}"
                      f" angle={decision.angle!r}"
                      f" conf={decision.confidence:.2f}"
                      f" trigger={decision.trigger}", flush=True)
            else:
                print(f"[门控] 事后标签：会判不回"
                      f"（{decision.trigger} {decision.reason}）；"
                      f"但 Agent 选择了回复，以 Agent 为准", flush=True)

        if agent_skipped and incoming.scope != "group" and incoming.voice_only:
            self.skipped_texts.append(incoming.text)
            print("[门控] Agent 不接话（[[不回]]）", flush=True)
            return {"ok": True, "reply": "", "skipped": "no-reply",
                    "agent_choice": "no-reply"}

        # 唱歌：识别到明确点歌请求就发预置歌曲。纯语音输入只发歌，不再重复念一遍
        # Agent 的文字；文字输入则让 Agent 的文字回复照常走 quick-reply，另外发歌。
        song = song_for_request(incoming.text)
        if song is not None:
            try:
                sent = self.client.send_segments(
                    incoming,
                    [{"type": "record", "data": {"file": str(song)}}])
            except Exception as exc:
                sent = None
                self.errors.append(f"唱歌发送失败：{exc}")
                print(f"[唱歌] 发送失败：{type(exc).__name__}: {exc}",
                      flush=True)
            if sent:
                self.sent_calls += 1
                self.handled += 1
                if self.gate is not None and incoming.scope == "group":
                    name = self.gate.bot_name or "助手"
                    self.gate.remember(f"{name}：[唱歌] {song.name}")
                print(f"[发送] 唱歌 #{self.sent_calls} {incoming.scope} "
                      f"{incoming.peer_id} file={song.name} "
                      f"mid={incoming.message_id}", flush=True)
                if incoming.voice_only:
                    result = {"ok": True, "skipped": "song-reply",
                              "voice": True, "song": True, "sent": sent}
                    if policy_info:
                        result["policy"] = policy_info
                    return result

        # 语音回复：纯语音输入自动语音；文字输入则由 Agent 用 [[语音]] 标记主动选择。
        # 合成后直接走 OneBot 发送，并在 HTTP 响应里**不给 reply**，
        # 避免 NapCat quick-reply 再发一条文本。
        if (self.speech is not None and self.voice_reply
                and (incoming.voice_only or wants_voice) and not agent_skipped):
            if wants_voice and not incoming.voice_only:
                print(f"[语音] Agent 选择语音回复（mid={incoming.message_id}）",
                      flush=True)
            try:
                from .voice import tts_text

                spoken = tts_text(str(reply or ""), self.voice_max_chars)
            except Exception as exc:
                self.errors.append(f"语音文本处理失败：{exc}")
                spoken = ""
            if spoken:
                try:
                    wav = self.speech.synthesize(spoken, self.media_dir)
                    sent = self.client.send_segments(
                        incoming,
                        [{"type": "record", "data": {"file": str(wav)}}])
                    if sent:
                        self.sent_calls += 1
                        self.handled += 1
                        if self.gate is not None and incoming.scope == "group":
                            name = self.gate.bot_name or "助手"
                            self.gate.remember(
                                f"{name}：[语音] {str(reply)[:200]}")
                        print(f"[发送] 语音 #{self.sent_calls} {incoming.scope} "
                              f"{incoming.peer_id} len={len(str(reply))} "
                              f"mid={incoming.message_id}", flush=True)
                        result = {"ok": True, "skipped": "voice-reply",
                                  "voice": True, "sent": sent}
                        if policy_info:
                            result["policy"] = policy_info
                        return result
                except Exception as exc:
                    self.errors.append(f"语音回复失败：{exc}")
                    print(f"[语音] 回复失败，回退文本："
                          f"{type(exc).__name__}: {exc}", flush=True)
            else:
                print("[语音] 回复过长或不可朗读，回退文本", flush=True)

        # 发送策略
        if self.send_mode == "never":
            print(f"[不发送] 桥已关闭主动发送（mid={incoming.message_id}）",
                  flush=True)
            result = {"ok": True, "skipped": "send-disabled", "reply": reply}
            if policy_info:
                result["policy"] = policy_info
            return result

        # auto：agent 可能已经自己发过同一句（它知道 API 地址），那就别再发
        if self.send_mode == "auto":
            recent = []
            try:
                recent = self.client.recent_self_texts(incoming, count=3)
            except Exception:
                recent = []
            if any(r.strip() == reply.strip() for r in recent if r):
                self.duplicates += 1
                print(f"[查重] 已发过同样内容，跳过发送"
                      f"（mid={incoming.message_id}）", flush=True)
                if self.gate is not None and incoming.scope == "group":
                    name = self.gate.bot_name or "助手"
                    self.gate.remember(f"{name}：{str(reply)[:200]}")
                return {"ok": True, "skipped": "duplicate-send", "reply": reply}

        self.sent_calls += 1
        print(f"[发送] #{self.sent_calls} {incoming.scope} {incoming.peer_id} "
              f"len={len(reply)} mid={incoming.message_id}", flush=True)
        try:
            sent = self.client.send(incoming, reply)
        except Exception as exc:
            self.errors.append(f"发送失败：{exc}")
            return {"ok": False, "error": str(exc), "reply": reply}
        self.handled += 1
        if (self.gate is not None and incoming.scope == "group"
                and sent):
            # 自己说过的话也要进上下文，否则 Agent 不知道群里刚才发生过什么
            name = self.gate.bot_name or "助手"
            self.gate.remember(f"{name}：{str(reply)[:200]}")
        return {"ok": True, "reply": reply, "sent": sent}

    def _record_gate(self, incoming: Incoming, reply: str,
                     agent_skipped: bool, decision: Any) -> None:
        """把"Agent 选择 + 门控判定"记下来，作为学习"何时说话"的标签。"""
        target = getattr(self, "gate_log", None)
        if target is None:
            return
        try:
            path = Path(target)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "group": incoming.peer_id,
                    "sender": incoming.sender_name,
                    "text": (incoming.text or "")[:200],
                    "agent_action": "no-reply" if agent_skipped else "spoke",
                    "gate_respond": bool(decision.respond),
                    "gate_role": decision.role,
                    "gate_reason": str(decision.reason)[:120],
                    "agent_reply": (reply or "")[:160],
                }, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _prepare_voice(self, incoming: Incoming) -> None:
        """NapCat 语音 → get_record(wav) → 本地 ASR 转写，并写进消息文本/消息段。"""
        import base64
        import hashlib
        import shutil
        import tempfile

        segments = incoming.segments
        records = [seg for seg in segments
                   if isinstance(seg, dict) and seg.get("type") == "record"]
        if not records:
            return
        has_text = any(
            isinstance(seg, dict) and seg.get("type") == "text"
            and str((seg.get("data") or {}).get("text") or "").strip()
            for seg in segments)
        has_media = any(
            isinstance(seg, dict) and seg.get("type") in ("image", "video", "file")
            for seg in segments)
        incoming.voice_only = not has_text and not has_media
        transcripts: list[str] = []
        for segment in records:
            if self.speech is None:
                continue
            data = segment.setdefault("data", {})
            result = None
            candidates: list[str] = []
            for key in ("file", "file_id", "path", "url"):
                value = str(data.get(key) or "")
                if value and value not in candidates:
                    candidates.append(value)
            for candidate in candidates:
                try:
                    candidate_result = self.client.get_record(candidate, "wav")
                except Exception as exc:
                    self.errors.append(f"get_record 失败：{exc}")
                    continue
                if (candidate_result.get("status") == "ok"
                        and isinstance(candidate_result.get("data"), dict)):
                    result = candidate_result
                    break
            if result is None:
                continue
            rdata = result.get("data") or {}
            path = str(rdata.get("file") or rdata.get("url") or "")
            source = Path(path) if path else None
            target = None
            try:
                base64_data = rdata.get("base64") or ""
                if self.media_dir is not None:
                    base = Path(self.media_dir)
                    base.mkdir(parents=True, exist_ok=True)
                    key_src = str(data.get("file") or data.get("file_id")
                                  or path or "voice")
                    target = base / ("voice-" + hashlib.sha1(
                        key_src.encode("utf-8")).hexdigest()[:12] + ".wav")
                    if not target.exists():
                        if source is not None and source.exists():
                            shutil.copyfile(source, target)
                        elif base64_data:
                            target.write_bytes(base64.b64decode(base64_data))
                elif source is not None and source.exists():
                    target = source
                elif base64_data:
                    tmp = Path(tempfile.gettempdir()) / "eel-voice"
                    tmp.mkdir(parents=True, exist_ok=True)
                    target = tmp / (hashlib.sha1(
                        str(data.get("file") or "voice").encode("utf-8")
                    ).hexdigest()[:12] + ".wav")
                    if not target.exists():
                        target.write_bytes(base64.b64decode(base64_data))
                if target is None or not target.exists():
                    raise RuntimeError("get_record 没有返回可读音频")
                data["local"] = str(target)
                transcript = self.speech.transcribe(target)
            except Exception as exc:
                self.errors.append(f"语音转写失败：{exc}")
                print(f"[语音] 转写失败：{type(exc).__name__}: {exc}",
                      flush=True)
                continue
            transcript = str(transcript or "").strip()
            if transcript:
                transcripts.append(transcript)
                print(f"[语音] 转写：{transcript[:120]}", flush=True)
            else:
                print("[语音] 转写为空", flush=True)
        if transcripts:
            joined = " ".join(transcripts)
            if incoming.voice_only:
                incoming.text = joined
            segments.append({"type": "text",
                             "data": {"text": "[语音转写（自动，可能不准）] "
                                              + joined}})
        elif incoming.voice_only:
            incoming.text = "[语音]"
            segments.append({"type": "text",
                             "data": {"text": "[语音]（未能转写）"}})

    def _cache_media(self, incoming: Incoming) -> None:
        """把图片等媒体下到本地，并在消息段里补 `local` 路径。

        为什么必须落盘：ACP 只传文本，模型看不到图；给了本地路径它才能用
        读图工具真的看。下载失败就保留原 URL，不假装成功。
        """
        import hashlib
        import urllib.request

        base = Path(self.media_dir)
        base.mkdir(parents=True, exist_ok=True)
        for segment in incoming.segments:
            if segment.get("type") != "image":
                continue
            data = segment.setdefault("data", {})
            url = str(data.get("url") or "")
            if not url.startswith("http"):
                continue
            suffix = Path(url.split("?")[0]).suffix or ".png"
            name = hashlib.sha1(url.encode()).hexdigest()[:12] + suffix
            target = base / name
            if not target.exists():
                try:
                    with urllib.request.urlopen(url, timeout=15) as resp:
                        target.write_bytes(resp.read())
                except Exception as exc:
                    self.errors.append(f"图片下载失败：{exc}")
                    continue
            data["local"] = str(target)

    def _describe_media(self, incoming: Incoming) -> None:
        """把图片描述写进消息段，供渲染时一并给 agent。

        视觉端点没配就跳过；调用失败只记一笔，不让图片把对话卡住。
        """
        if self.vision_config is None or not getattr(
                self.vision_config, "ready", False):
            return
        from .vision import annotate

        for note in annotate(incoming.segments, self.vision_config):
            incoming.segments.append({"type": "text",
                                      "data": {"text": f"[图片内容] {note}"}})

    def stats(self) -> dict[str, Any]:
        return {"handled": self.handled, "skipped": self.skipped,
                "denied": self.denied, "duplicates": self.duplicates,
                "errors": len(self.errors),
                "last_errors": self.errors[-3:]}


def serve_http(bot: Bot, host: str = "127.0.0.1", port: int = 8080,
               stop: Callable[[], bool] = lambda: False) -> None:
    """接收 OneBot 的 HTTP 上报（NapCat 配置里填这个地址）。

    一次请求一条事件，同步处理。演示够用；量大时应改异步或投队列。
    """
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _respond(self, code: int, content_type: str,
                     payload: bytes) -> None:
            """写响应；客户端先断开不算错误。

            实测：健康检查用短超时轮询，客户端断开时 `wfile.write` 抛
            `ConnectionAbortedError: [WinError 10053]`，而 socketserver 会把
            整条 traceback 打到 stderr——日志里全是噪音，真正的错误被淹没。
            """
            try:
                self.send_response(code)
                self.send_header("content-type", content_type)
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionAbortedError,
                    ConnectionResetError):
                pass

        def do_GET(self) -> None:            # noqa: N802
            """健康检查：GET /health → 活着、跑了多久、处理了几条、最近错误。

            没有这个接口时，"不回话"只能靠翻日志猜——分不清是进程死了、
            桥断了、还是门控把消息拦了。
            """
            import json as _json

            if not (self.path or "").startswith("/health"):
                self.send_response(404)
                self.end_headers()
                return
            payload = _json.dumps({
                "ok": True,
                "uptime_s": round(time.time() - started_at, 1),
                "handled": getattr(bot, "handled", 0),
                "skipped": getattr(bot, "skipped", 0),
                "denied": getattr(bot, "denied", 0),
                "gated": len(getattr(bot, "skipped_texts", []) or []),
                "errors": list(getattr(bot, "errors", []) or [])[-3:],
            }, ensure_ascii=False).encode()
            self._respond(200, "application/json", payload)

        def _read_body(self) -> bytes:
            """读请求体。**必须支持 chunked**：NapCat 就用它，没有 content-length。

            第一版只读 content-length，于是 NapCat 的每次上报都变成空 body，
            bot 把它当心跳忽略——现象是"用户发了消息但毫无反应"。
            """
            if "chunked" in (self.headers.get("transfer-encoding") or "").lower():
                chunks: list[bytes] = []
                while True:
                    size_line = self.rfile.readline().strip()
                    if not size_line:
                        break
                    try:
                        size = int(size_line.split(b";")[0], 16)
                    except ValueError:
                        break
                    if size == 0:
                        self.rfile.readline()      # 结尾 CRLF
                        break
                    chunks.append(self.rfile.read(size))
                    self.rfile.read(2)             # 每块后的 CRLF
                return b"".join(chunks)
            length = int(self.headers.get("content-length") or 0)
            return self.rfile.read(length) if length else b""

        def do_POST(self) -> None:            # noqa: N802
            raw = self._read_body()
            # 访问日志：不打印就没有证据判断"桥到底有没有上报"
            print(f"[上报] {self.client_address[0]}:{self.client_address[1]} "
                  f"{len(raw)}B "
                  f"te={self.headers.get('transfer-encoding') or '-'} "
                  f"{raw[:80].decode('utf-8', 'replace')}", flush=True)
            try:
                event = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._reply(400, {"ok": False, "error": "bad json"})
                return
            try:
                result = bot.handle(event)
            except Exception as exc:          # 单个事件出错不能拖垮服务
                bot.errors.append(f"handle 异常：{type(exc).__name__}: {exc}")
                print(f"[错误] 处理事件时异常：{type(exc).__name__}: {exc}",
                      flush=True)
                result = {"ok": False, "error": str(exc)}
            print(f"[处理] ok={result.get('ok')} "
                  f"skipped={result.get('skipped', '-')} "
                  f"reply={str(result.get('reply', ''))[:40]!r}", flush=True)
            self._reply(200 if result.get("ok") else 500, result)

        def _reply(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            return                            # 静默：日志走我们自己的

    started_at = time.time()
    class _Server(ThreadingHTTPServer):
        """每个请求一个线程。

        原来是 HTTPServer + handle_request 单线程循环：一个客户端连上不发数据
        （或发完不读响应），整个服务就被堵住，别的连接全部超时——实测
        NapCat 上报和健康检查互相饿死。
        """
        daemon_threads = True

        def handle_error(self, request, client_address) -> None:
            exc = sys.exc_info()[1]
            if isinstance(exc, (BrokenPipeError, ConnectionAbortedError,
                                ConnectionResetError)):
                return            # 客户端断开：正常现象，不记
            print(f"[错误] 请求处理异常：{type(exc).__name__}: {exc}",
                  flush=True)

    httpd = _Server((host, port), Handler)
    print(f"OneBot 上报地址：http://{host}:{port}/  （填到桥的 HTTP 上报里）")
    try:
        while not stop():
            try:
                httpd.handle_request()        # 一次一条，便于 Ctrl-C
            except Exception as exc:          # 跑完这一条继续，不退出
                print(f"[错误] 请求循环异常：{type(exc).__name__}: {exc}",
                      flush=True)
    finally:
        httpd.server_close()
