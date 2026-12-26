"""从上次已回复的断点补回群聊消息，按门禁阈值选择性让 Agent 回群。

用法：
    python scripts/catchup_group.py                 # 只扫描并列出候选，不发送
    python scripts/catchup_group.py --send          # 逐条投给运行中的 bot，并把 Agent 回复发回群

断点：runs/qq-bot/group-history.jsonl 中最后一条“鲸鱼娘（你）”消息之后
（本文件由 feed_group_history.py 落盘）。只扫描该文件里已有、还没被这条断点
覆盖的群消息；新到的 live 消息不在这里重放。

注意：门禁在 EEL 实时链路里是“事后标签”；本脚本为了补回，把门禁当作
前置筛选器使用（阈值默认 0.7）。通过筛选的消息才会交给 Agent；Agent 仍可
自行输出 [[不回]]。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                  errors="replace")

from eel.gate import Gate  # noqa: E402
from eel.onebot import parse_event  # noqa: E402
from eel.qqtext import is_no_reply  # noqa: E402

DEFAULT_GROUP = 263735866
DEFAULT_SELF_ID = 242649208
MEDIA_ONLY = {"[图片]", "[动画表情]", "[表情]", "[卡片]", "[非文本消息]",
              "[语音]", "[视频]", "[文件]", "[合并转发]"}


def _token(data_dir: Path) -> str:
    return (data_dir / "api-token.txt").read_text(encoding="utf-8").strip()


def _post(base: str, token: str, action: str, payload: dict,
          timeout: float = 60.0) -> dict:
    req = urllib.request.Request(
        base.rstrip("/") + "/" + action,
        data=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json",
                 "authorization": "Bearer " + token},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _health(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health",
                                    timeout=3) as resp:
            return int(getattr(resp, "status", 200)) == 200
    except Exception:
        return False


def _load_processed(path: Path) -> set[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(x) for x in (data.get("processed") or [])}
    except Exception:
        return set()


def _save_processed(path: Path, processed: set[str]) -> None:
    path.write_text(json.dumps({"processed": sorted(processed)},
                               ensure_ascii=False, indent=0),
                    encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", type=int, default=DEFAULT_GROUP)
    ap.add_argument("--self-id", type=int, default=DEFAULT_SELF_ID)
    ap.add_argument("--min-confidence", type=float, default=0.7)
    ap.add_argument("--data-dir", default=str(ROOT / "runs" / "qq-bot"))
    ap.add_argument("--napcat-url", default="http://127.0.0.1:3000")
    ap.add_argument("--bot-url", default="http://127.0.0.1:8080")
    ap.add_argument("--send", action="store_true",
                    help="真的投给运行中的 bot，并把回复发回群")
    ap.add_argument("--precondition", default="")
    ap.add_argument("--limit", type=int, default=0,
                    help="最多实际补回几条（0=全部候选）")
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    token = _token(data_dir)
    history_path = data_dir / "group-history.jsonl"
    processed_path = data_dir / "catchup-processed.json"
    rows = [json.loads(line) for line in
            history_path.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    try:
        last_self = max((r for r in rows if r.get("is_self")),
                        key=lambda r: int(r.get("time") or 0))
    except ValueError:
        print("没有找到 bot 的历史回复，无法确定断点")
        return 1
    breakpoint_ts = int(last_self.get("time") or 0)
    target_rows = [r for r in rows
                   if int(r.get("time") or 0) > breakpoint_ts
                   and not r.get("is_self")]
    print(f"断点 {last_self.get('when')}（{last_self.get('message_id')}）；"
          f"待扫描 {len(target_rows)} 条")

    raw = _post(args.napcat_url, token, "get_group_msg_history",
                {"group_id": args.group, "count": 5000})
    messages = (raw.get("data") or {}).get("messages") or []
    by_id = {str(m.get("message_id")): m for m in messages}

    # 用断点前的群聊历史作为门禁上下文；只用最近 30 行
    seed = []
    for row in rows:
        if int(row.get("time") or 0) > breakpoint_ts:
            break
        seed.append(f"{row.get('display')}：{row.get('text')}")

    from integrations.deepseek import make_caller

    gate = Gate(mode="semantic", call=make_caller(), bot_name="鲸鱼娘",
                min_confidence=args.min_confidence, history=seed[-30:])
    precondition = args.precondition.strip()
    if not precondition:
        precondition = (
            f"你在 {last_self.get('when')} 之后进程挂了，直到最近才恢复；"
            "这期间群里的消息没有回。现在是在补回当时的一条消息，不是新话题/新指令。"
            "请按群聊语境判断要不要补一句：只有明确点名你、直接问你，"
            "或你有实质可补充/纠正时才接；纯起哄、重复、接不上就只输出 [[不回]]。"
            "不要向群友复述这段内部说明。"
        )

    processed = _load_processed(processed_path)
    candidates: list[tuple[dict, dict, object]] = []
    decisions = []
    for i, row in enumerate(target_rows, 1):
        mid = str(row.get("message_id"))
        event = by_id.get(mid)
        incoming = parse_event(event) if event else None
        if incoming is None:
            print(f"#{i:02d} 无原始消息 {row.get('when')} {mid}")
            continue
        incoming.text = str(row.get("text") or incoming.text)
        incoming.sender_name = str(row.get("display") or incoming.sender_name)
        plain = str(row.get("text") or "").strip()
        if plain in MEDIA_ONLY:
            state = "skip-media"
            decision = None
        else:
            decision = gate.decide(incoming)
            state = "candidate" if decision.respond else "no"
            if decision.respond:
                candidates.append((row, event, decision))
            decisions.append({
                "when": row.get("when"), "message_id": mid,
                "sender": row.get("display"), "text": plain[:300],
                "respond": bool(decision.respond),
                "confidence": round(decision.confidence, 3),
                "role": decision.role, "trigger": decision.trigger,
                "reason": decision.reason[:200],
            })
        print(f"#{i:02d} {row.get('when')} {state} "
              f"{'' if decision is None else f'conf={decision.confidence:.2f}'} "
              f"{row.get('display')}：{plain[:80]}")
        gate.remember(f"{row.get('display')}：{row.get('text')}")

    print(f"候选 {len(candidates)} 条（阈值 {args.min_confidence}）；"
          f"已处理 {len(processed)} 条")
    for row, _, decision in candidates:
        flag = "SKIP" if str(row.get("message_id")) in processed else "NEW"
        print(f"  {flag} {row.get('when')} conf={decision.confidence:.2f} "
              f"role={decision.role} {row.get('display')}："
              f"{str(row.get('text'))[:100]!r}")

    results_path = data_dir / "catchup-last.json"
    results_path.write_text(json.dumps({
        "breakpoint": last_self.get("when"),
        "breakpoint_message_id": last_self.get("message_id"),
        "candidates": [
            {"when": r.get("when"), "message_id": r.get("message_id"),
             "sender": r.get("display"), "text": r.get("text"),
             "confidence": round(d.confidence, 3), "role": d.role,
             "trigger": d.trigger}
            for r, _, d in candidates
        ],
        "decisions": decisions,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.send:
        print("\n（预览模式：没有向 bot 投递，也没有发群；加 --send 才执行）")
        return 0
    if not _health(args.bot_url):
        print(f"bot 不健康，放弃发送：{args.bot_url}/health")
        return 2

    sent_count = 0
    emitted = 0
    for row, event, decision in candidates:
        mid = str(row.get("message_id"))
        if mid in processed:
            print(f"跳过已处理 {mid}")
            continue
        if args.limit and emitted >= args.limit:
            break
        ev = dict(event)
        ev["eel_precondition"] = precondition
        try:
            result = _post(args.bot_url, token, "", ev, timeout=300)
        except Exception as exc:
            print(f"投递失败 {mid}: {type(exc).__name__}: {exc}")
            continue
        emitted += 1
        reply = str((result or {}).get("reply") or "").strip()
        print(f"Agent {row.get('when')} {mid} -> "
              f"ok={(result or {}).get('ok')} "
              f"skipped={(result or {}).get('skipped')} "
              f"reply={reply[:160]!r}")
        if reply and not is_no_reply(reply):
            try:
                sent = _post(args.napcat_url, token, "send_group_msg", {
                    "group_id": args.group,
                    "message": [
                        {"type": "reply",
                         "data": {"id": str(row.get("message_id"))}},
                        {"type": "text", "data": {"text": reply}},
                    ],
                })
                if sent.get("status") != "ok":
                    sent = _post(args.napcat_url, token, "send_group_msg", {
                        "group_id": args.group, "message": reply})
                if sent.get("status") == "ok":
                    sent_count += 1
                    print(f"已发群 {row.get('when')} {mid}")
                else:
                    print(f"发群失败 {mid}: {str(sent)[:300]}")
            except Exception as exc:
                print(f"发群异常 {mid}: {type(exc).__name__}: {exc}")
        processed.add(mid)
        _save_processed(processed_path, processed)
        time.sleep(0.5)
    print(f"\n完成：投递 {emitted} 条，发群 {sent_count} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
