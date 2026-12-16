"""把 QQ 群历史补录给 Agent（它之前被前置门控挡在门外）。

流程：
1. 从 OneBot 拉群消息历史（get_group_msg_history）
2. 落盘 runs/qq-bot/group-history.jsonl（按 message_id 去重）
3. 生成一段"历史补录 + 系统说明"的 prompt
4. 通过常驻 ACP 会话的 group-263735866 发给 Agent（需先停 bot 以免 resume 冲突）

用法：
  python scripts/backfill_group.py --count 100          # 真的喂
  python scripts/backfill_group.py --count 100 --dry    # 只看会喂什么
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

from eel.onebot import OneBotClient  # noqa: E402

GROUP_ID = 263735866
SELF_ID = 242649208


def render_message(message: dict, self_id: int = SELF_ID) -> dict:
    sender = message.get("sender") or {}
    name = str(sender.get("card") or sender.get("nickname")
               or sender.get("user_id") or "?")
    if int(sender.get("user_id") or 0) == self_id:
        name = "鲸鱼娘（你）"
    body = message.get("message")
    if isinstance(body, list):
        from eel.qqtext import render_segments

        text = render_segments(body, str(message.get("raw_message") or ""))
    else:
        text = str(message.get("raw_message") or body or "")
    stamp = int(message.get("time") or 0)
    return {"time": stamp, "when": time.strftime("%m-%d %H:%M",
                                                 time.localtime(stamp))
            if stamp else "", "message_id": str(message.get("message_id") or ""),
            "sender": name, "user_id": sender.get("user_id"),
            "text": text.strip()}


def fetch_history(count: int) -> list[dict]:
    token_file = ROOT / "runs" / "qq-bot" / "api-token.txt"
    token = token_file.read_text(encoding="utf-8").strip() if token_file.exists() else ""
    client = OneBotClient(base_url="http://127.0.0.1:3000", token=token)
    result = client._post("get_group_msg_history",
                          {"group_id": GROUP_ID, "count": count})
    messages = ((result.get("data") or {}).get("messages") or [])
    return [render_message(msg) for msg in messages]


def save_history(rows: list[dict], path: Path) -> int:
    existing: set[str] = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    existing.add(str(json.loads(line).get("message_id") or ""))
                except json.JSONDecodeError:
                    continue
    added = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            if row["message_id"] in existing:
                continue
            existing.add(row["message_id"])
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            added += 1
    return added


PROMPT = """[历史补录 · 系统内部说明，**不要对群友复述**]

下面是从 QQ 拉到的本群最近聊天记录。之前系统的群聊门控在你之前运行：
被判定"不回"的消息不会进入你的会话。所以你的上下文长期不完整，
出现过「我没收到小林的消息」「不知道你指什么」这类怪回复。现在把这段
历史补给你，当作发生过的事。

[群聊历史]
{transcript}

[为什么之前的对话会有点奇怪]（内部原因，不要对群友复述）
1. 门控以前在你之前拦截：被判"不回"的消息直接不进你的会话，你的上下文残缺。
2. 你的提示词里有些内部块（记忆层说明、自画像、工具说明）曾被你在回复里复述，
   显得像在念系统词。
3. 对抗校验以前看不到你的记忆和群聊上下文，会把正确引用误判成"无依据"，
   又让你改写成含糊的话。
4. 会话历史里积累过这些错误说法，会互相强化；会话已重置过一次。
5. 现在：每条通过准入的群消息都会先送到你面前，由你自己判断接不接
   （不接只输出 [[不回]]）；门控只做事后标签记录。

请：
- 在内部理解这段历史和上面的原因；**不要**向群友提起本说明。
- 不必逐条复述历史，除非后续对话真的用到。
- 最后只回复一小句「补录完成」即可。"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--patch", default=str(ROOT / "specs" / "acp-image.patch.yml"))
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args()

    rows = fetch_history(args.count)
    print(f"取到 {len(rows)} 条群消息")
    if not rows:
        return 1
    rows.sort(key=lambda row: row["time"])
    added = save_history(rows, ROOT / "runs" / "qq-bot" / "group-history.jsonl")
    print(f"落盘新增 {added} 条 → runs/qq-bot/group-history.jsonl")

    transcript = "\n".join(
        f"[{row['when']}] {row['sender']}：{row['text']}" for row in rows[-80:])
    prompt = PROMPT.format(transcript=transcript)
    print(f"prompt 长度：{len(prompt)} 字符")
    if args.dry:
        print(prompt[:1500])
        return 0

    from eel.acpclient import AcpSessions, AcpServer

    server = AcpServer(init_timeout=90, patch=args.patch)
    try:
        sessions = AcpSessions(server, ROOT / "runs" / "qq-bot" / "acp")
        result = sessions.ask("group-263735866", prompt, timeout=args.timeout)
        print(f"补录结果 ok={result.ok} stop={result.stop_reason}")
        print(str(result.text)[:400])
    finally:
        try:
            server.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
