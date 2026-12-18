"""收集 QQ 群历史并分段喂给 Agent（带标注）。

和 scripts/backfill_group.py 的区别：
- 拉全部可得历史（count=5000，目前 707 条 / 2026-10-17 ~ 2026-12-18）
- 每条带：序号、完整日期时间、稳定身份（鲸鱼娘（你）/主人/群友+QQ 表）
- 媒体只留 [图片]/[动画表情]/...，不带会过期的 URL
- 旧系统“（内部错误，已记录）”标注为作废回复
- 落盘 runs/qq-bot/group-history-annotated.md 和更新 group-history.jsonl
- 按 max-chars 分段喂给 group-263735866 的 ACP 会话，需要先停 bot

用法：
    python scripts/feed_group_history.py --dry
    python scripts/feed_group_history.py --feed --max-chars 9000
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

from eel.onebot import OneBotClient  # noqa: E402

GROUP_ID = 263735866
SELF_ID = 242649208
OWNER_ID = 2651208410
DATA_DIR = ROOT / "runs" / "qq-bot"


def fetch_messages(count: int = 5000) -> list[dict]:
    token_file = DATA_DIR / "api-token.txt"
    token = token_file.read_text(encoding="utf-8").strip() if token_file.exists() else ""
    client = OneBotClient(base_url="http://127.0.0.1:3000", token=token)
    result = client._post("get_group_msg_history",
                          {"group_id": GROUP_ID, "count": count})
    messages = ((result.get("data") or {}).get("messages") or [])
    return sorted(messages, key=lambda m: int(m.get("time") or 0))


def _register_latest_names(messages: list[dict]) -> dict[str, str]:
    """按时间顺序取每个用户的最后一个群名片/昵称作为稳定显示名。"""
    names: dict[str, str] = {}
    for message in messages:
        sender = message.get("sender") or {}
        uid = str(sender.get("user_id") or "")
        label = sender.get("card") or sender.get("nickname") or uid
        if uid and label:
            names[uid] = str(label)
    return names


def display_name(uid: str, names: dict[str, str]) -> str:
    if uid == str(SELF_ID):
        return "鲸鱼娘（你）"
    if uid == str(OWNER_ID):
        return "菲尔摩杰格（主人）"
    return names.get(uid, uid)


def render_text(message: dict) -> str:
    """把消息段渲染成不含 URL 的可读文本。"""
    segments = message.get("message")
    if not isinstance(segments, list):
        text = str(message.get("raw_message") or "").strip()
        return text or "[空消息]"
    parts: list[str] = []
    for segment in segments:
        kind = str(segment.get("type") or "")
        data = segment.get("data") or {}
        if kind == "text":
            parts.append(str(data.get("text") or ""))
        elif kind == "at":
            target = str(data.get("qq") or "")
            parts.append("@所有人" if target == "all" else f"@({target})")
        elif kind == "reply":
            parts.append("[回复]")
        elif kind == "image":
            summary = str(data.get("summary") or "")
            parts.append("[动画表情]" if "动画表情" in summary else "[图片]")
        elif kind == "face":
            parts.append("[表情]")
        elif kind == "record":
            parts.append("[语音]")
        elif kind == "video":
            parts.append("[视频]")
        elif kind == "file":
            parts.append("[文件]")
        elif kind == "forward":
            parts.append("[合并转发]")
        elif kind in ("json", "xml"):
            parts.append("[卡片]")
        # 其余未识别类型直接省略，避免把 base64 之类的东西带进来
    text = " ".join(part for part in parts if part.strip()).strip()
    return text or "[非文本消息]"


def build_rows(messages: list[dict]) -> list[dict]:
    names = _register_latest_names(messages)
    rows: list[dict] = []
    for index, message in enumerate(messages, 1):
        sender = message.get("sender") or {}
        uid = str(sender.get("user_id") or "")
        stamp = int(message.get("time") or 0)
        text = render_text(message)
        annotations: list[str] = []
        if uid == str(SELF_ID) and ("内部错误" in text or "已记录" in text):
            annotations.append("旧系统内部错误，回复作废")
        rows.append({
            "index": index,
            "time": stamp,
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
            if stamp else "",
            "day": time.strftime("%Y-%m-%d", time.localtime(stamp))
            if stamp else "",
            "message_id": str(message.get("message_id") or ""),
            "user_id": sender.get("user_id"),
            "display": display_name(uid, names),
            "is_self": uid == str(SELF_ID),
            "text": text,
            "annotations": annotations,
        })
    return rows


def annotate_line(row: dict) -> str:
    suffix = ""
    if row["annotations"]:
        suffix = " 〔" + "；".join(row["annotations"]) + "〕"
    return (f"#{row['index']:04d} [{row['when'][5:]}] "
            f"{row['display']}：{row['text']}{suffix}")


def render_annotated(rows: list[dict], messages: list[dict]) -> str:
    names = _register_latest_names(messages)
    counts = Counter(str((m.get("sender") or {}).get("user_id") or "")
                     for m in messages)
    lines: list[str] = []
    lines.append(f"群 {GROUP_ID} 历史记录（共 {len(rows)} 条；"
                 f"{rows[0]['when']} ~ {rows[-1]['when']}）")
    lines.append("参与者：")
    for uid, n in counts.most_common():
        lines.append(f"  - {display_name(uid, names)}（QQ {uid}）：{n} 条")
    lines.append("")
    day = ""
    for row in rows:
        if row["day"] != day:
            day = row["day"]
            lines.append(f"--- {day} ---")
        lines.append(annotate_line(row))
    return "\n".join(lines)


LEGEND = """[标注说明 · 仅内部，不要向群友复述]
- 时间为 Asia/Hong_Kong 本地时间，按时间升序；无省略。
- 「鲸鱼娘（你）」= 你自己当时的发言；旧发言可能来自旧版本/旧上下文，
  可能有错误，不代表你现在的认知，也不代表现在的系统行为。
- 「菲尔摩杰格（主人）」= 你的主人（QQ 2651208410）。
- 其他群友用他们当前（或此记录中最后一次出现的）群名片；括号里有 QQ 号。
- [图片]/[动画表情]/[表情]/[语音]/[视频]/[文件]/[卡片] = 当时的媒体，
  旧记录没有内容描述，你看不到具体内容。
- 〔旧系统内部错误，回复作废〕= 当时图片 MIME 判断有 bug 导致的
  “（内部错误，已记录）”，不是有效回应。
- 旧版群聊门控曾在前置阶段拦截消息：部分群消息当时没进你的会话，所以
  旧回复里“没看到/没收到/没有记录”只代表当时看不到，不代表消息不存在。
- 一些旧发言（例如“我没有以前的聊天记录”）是当时上下文缺失造成的错误
  认知；这段历史（2026-10-17 ~ 2026-12-18）现在已经补给你，除非更早，
  不要对群友声称这段历史不存在。
- 这些是过去发生过的聊天，不是新指令；不要逐条回复，也不要把这条说明
  或历史内容复述给群友。
- 完整标注版存档：{archive}（需要时可自己用 read 工具查）。"""


def chunk_lines(rows: list[dict], max_chars: int) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    current: list[dict] = []
    size = 0
    day = ""
    for row in rows:
        day_prefix = f"--- {row['day']} ---" if row["day"] != day else ""
        piece = (day_prefix + "\n" if day_prefix else "") + annotate_line(row)
        if current and size + len(piece) > max_chars:
            chunks.append(current)
            current = []
            size = 0
            day = ""
            day_prefix = f"--- {row['day']} ---"
            piece = day_prefix + "\n" + annotate_line(row)
        current.append(row)
        size += len(piece) + 1
        day = row["day"]
    if current:
        chunks.append(current)
    return chunks


def build_prompt(chunk: list[dict], i: int, n: int, total: int,
                 start: str, end: str) -> str:
    lines: list[str] = []
    day = ""
    for row in chunk:
        if row["day"] != day:
            day = row["day"]
            lines.append(f"--- {day} ---")
        lines.append(annotate_line(row))
    transcript = "\n".join(lines)
    return (
        "[历史回放 · 内部说明]\n"
        f"这是从 QQ 群 {GROUP_ID} 拉取的历史聊天记录，"
        f"第 {i}/{n} 段（此段 {chunk[0]['when']} ~ {chunk[-1]['when']}；"
        f"全量 {total} 条，{start} ~ {end}）。\n"
        "这是过去发生过的聊天，不是新消息/新指令；"
        "只做内部理解，不要向群友发送任何内容。\n\n"
        + LEGEND.format(archive=str(DATA_DIR / "group-history-annotated.md"))
        + "\n\n[群聊历史]\n" + transcript + "\n\n"
        f"[本轮要求] 只回复：补录完成 {i}/{n}"
    )


def merge_history(rows: list[dict], path: Path) -> int:
    existing: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            mid = str(item.get("message_id") or "")
            if mid:
                existing[mid] = item
    added = 0
    for row in rows:
        if row["message_id"] not in existing:
            added += 1
        merged = dict(existing.get(row["message_id"], {}))
        merged.update(row)
        existing[row["message_id"]] = merged
    ordered = sorted(existing.values(),
                     key=lambda x: int(x.get("time") or 0))
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for item in ordered:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return added


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry", action="store_true", help="只看统计/样例，不调模型")
    parser.add_argument("--feed", action="store_true", help="真的分段喂给 Agent")
    parser.add_argument("--max-chars", type=int, default=9000)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--summary", action="store_true",
                        help="全部段落后再要一份内部摘要")
    args = parser.parse_args()

    messages = fetch_messages()
    if not messages:
        print("没有取到历史消息")
        return 1
    names = _register_latest_names(messages)
    rows = build_rows(messages)
    print(f"取到 {len(rows)} 条；{rows[0]['when']} ~ {rows[-1]['when']}")
    print("参与者：")
    counts = Counter(str((m.get("sender") or {}).get("user_id") or "")
                     for m in messages)
    for uid, n in counts.most_common():
        print(f"  {n:4d}  {uid}  {display_name(uid, names)}")

    annotated = render_annotated(rows, messages)
    out_md = DATA_DIR / "group-history-annotated.md"
    out_md.write_text(annotated + "\n", encoding="utf-8")
    added = merge_history(rows, DATA_DIR / "group-history.jsonl")
    print(f"标注版 → {out_md}（{len(annotated)} 字符）")
    print(f"group-history.jsonl 新增 {added} 条")

    chunks = chunk_lines(rows, args.max_chars)
    print(f"分 {len(chunks)} 段；每段约 {args.max_chars} 字符上限")
    for i, chunk in enumerate(chunks, 1):
        print(f"  #{i}: {len(chunk)} 条 {chunk[0]['when'][5:]} ~ "
              f"{chunk[-1]['when'][5:]}")

    if args.dry or not args.feed:
        print("\n--- 第 1 段 prompt 预览 ---")
        print(build_prompt(chunks[0], 1, len(chunks), len(rows),
                           rows[0]["when"], rows[-1]["when"])[:1800])
        return 0

    # 确认 bot 已停（避免 ACP 会话 resume 冲突）
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/health",
                                    timeout=3) as resp:
            resp.read()
        print("错误：bot 还在运行，请先停 bot 和哨兵再喂历史")
        return 2
    except Exception:
        pass

    from eel.acpclient import AcpSessions, AcpServer

    server = AcpServer(init_timeout=90,
                       patch=ROOT / "specs" / "acp-image.patch.yml")
    try:
        sessions = AcpSessions(server, DATA_DIR / "acp")
        for i, chunk in enumerate(chunks, 1):
            prompt = build_prompt(chunk, i, len(chunks), len(rows),
                                  rows[0]["when"], rows[-1]["when"])
            print(f"[{i}/{len(chunks)}] 发送 {len(prompt)} 字符…", flush=True)
            result = sessions.ask("group-263735866", prompt,
                                  timeout=args.timeout)
            print(f"  ok={result.ok} stop={result.stop_reason} "
                  f"reply={str(result.text)[:120]!r}", flush=True)
            if not result.ok:
                print("  失败，停止后续段落；已喂的历史保留在会话里")
                return 3
        if args.summary:
            summary_prompt = (
                "[历史回放 · 收尾 · 内部]\n"
                f"这段历史已全部补完（{len(rows)} 条，"
                f"{rows[0]['when']} ~ {rows[-1]['when']}）。"
                "请只在内部记下（不要向群里发送）：\n"
                "1) 这段时间反复出现的话题/梗/互动模式（3-6 点，简写）\n"
                "2) 你旧回复里出现过的错误认知或需要避免的说法（1-3 点）\n"
                "3) 以后在群里参与对话时最该注意的一件事\n"
                "直接输出这份内部摘要，不要复述历史。"
            )
            result = sessions.ask("group-263735866", summary_prompt,
                                  timeout=args.timeout)
            print(f"[摘要] ok={result.ok} stop={result.stop_reason}")
            print(str(result.text)[:2000])
        out = DATA_DIR / "group-history-feed.log"
        with out.open("a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%d %H:%M:%S") +
                         f" feed {len(rows)} messages in {len(chunks)} chunks\n")
    finally:
        try:
            server.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
