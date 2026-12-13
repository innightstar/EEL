"""把群聊天记录"喂"进记忆层。

## 目的

让它从真实群聊里学到三样东西：

1. **谁是谁**：成员称呼、身份、各自的偏好（`成员 小林 称呼=…`）
2. **群里的规矩**：大家讨厌什么、习惯什么风格
3. **可复用的事实**：技术结论、项目信息

## 三条安全线

| 线 | 为什么 |
|---|---|
| **跳过 bot 自己的发言** | 否则等于让它学自己的口气，越学越偏 |
| **默认 dry-run** | 先看抽出来什么，再决定写不写；批量写入不可轻易回退 |
| **按发言者标注** | 人物相关的事实必须带发言者，否则张冠李戴（这正是上一轮修的问题） |

## 用法

```bash
python scripts/ingest_history.py --group 263735866 --count 100 --dry-run
python scripts/ingest_history.py --group 263735866 --count 100 --write
```
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.memory import MemoryStore, validate  # noqa: E402
from eel.qqtext import strip_cq  # noqa: E402

TOKEN = ""
BASE = "http://127.0.0.1:3000"

PROMPT = """下面是群里的一段真实聊天。请从中抽取**值得长期记住**的信息。

对话：
{conversation}

只抽这四类：

- entity：**人物**——某个成员的称呼、身份、擅长什么（key 必须写成
  「成员 <昵称> <属性>」，例如「成员 小林 称呼」；value 里写清是谁）
- entity：话题实体——常聊的作品、项目、工具的正式名字
- preference：这个群的**共同偏好/规矩**（例如"不要刷屏"、"回答别太长"）
- fact：可复用的事实结论（技术细节、版本、结论），**而且要能脱离这段对话独立成立**

严格规则：
1. 不要抽情绪、玩笑、寒暄、时间戳、一次性的对话调度。
2. 人物相关的内容必须带具体人：写"某成员"，不要写"用户"。
3. 不确定的不要抽。宁缺毋滥。
4. value 上限 300 字，key 上限 40 字。

输出严格 JSON：
{{"memories": [{{"kind": "entity|preference|fact", "key": "...", "value": "...",
                 "confidence": 0到1}}], "nothing_reason": "…"}}
"""


def call(action: str, payload: dict, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{BASE}/{action}", data=data, method="POST",
        headers={"content-type": "application/json",
                 "authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def fetch(group: int, count: int, self_id: int) -> list[dict]:
    """取最近 count 条，按时间正序，跳过 bot 自己的消息。"""
    body = call("get_group_msg_history", {"group_id": group, "count": count})
    messages = (body.get("data") or {}).get("messages") or []
    kept: list[dict] = []
    for msg in messages:
        uid = int(msg.get("user_id") or 0)
        if uid == self_id:
            continue                    # 不学自己的口气
        sender = msg.get("sender") or {}
        name = str(sender.get("card") or sender.get("nickname") or uid)
        text = strip_cq(str(msg.get("raw_message") or ""))
        if not text.strip():
            continue                    # 纯图/纯表情跳过
        kept.append({"uid": uid, "name": name, "text": text,
                     "seq": msg.get("message_id")})
    return kept


@dataclass
class IngestReport:
    messages: int = 0
    batches: int = 0
    candidates: int = 0
    written: int = 0
    skipped_invalid: int = 0
    skipped_dup: int = 0
    errors: list[str] = field(default_factory=list)

    def render(self) -> str:
        return (f"消息 {self.messages} 条 → {self.batches} 段；"
                f"候选 {self.candidates} 条，写入 {self.written}，"
                f"非法 {self.skipped_invalid}，重复 {self.skipped_dup}，"
                f"错误 {len(self.errors)}")


def batches(messages: list[dict], size: int) -> list[str]:
    chunks: list[str] = []
    for start in range(0, len(messages), size):
        window = messages[start:start + size]
        lines = [f"{m['name']}({m['uid']}): {m['text'][:300]}" for m in window]
        chunks.append("\n".join(lines))
    return chunks


def main(argv: list[str] | None = None) -> int:
    global TOKEN
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

    parser = argparse.ArgumentParser()
    parser.add_argument("--group", type=int, required=True)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--batch", type=int, default=15)
    parser.add_argument("--self-id", type=int, default=242649208)
    parser.add_argument("--token", default="")
    parser.add_argument("--root", default="runs/qq-bot/memory")
    parser.add_argument("--write", action="store_true",
                        help="真的写进记忆层（默认只看不写）")
    args = parser.parse_args(argv)

    TOKEN = args.token or _read_token()
    store = MemoryStore(Path(args.root))
    scope = f"group-{args.group}"

    messages = fetch(args.group, args.count, args.self_id)
    report = IngestReport(messages=len(messages))
    if not messages:
        print("没有可用的文字消息")
        return 0

    from integrations.deepseek import make_caller

    caller = make_caller()
    for chunk in batches(messages, args.batch):
        report.batches += 1
        try:
            raw = caller(PROMPT.format(conversation=chunk))
        except Exception as exc:
            report.errors.append(f"抽取失败：{exc}")
            continue
        candidates = _dedupe(_parse(raw))
        report.candidates += len(candidates)
        for candidate in candidates:
            errors = validate(candidate)
            if errors:
                report.skipped_invalid += 1
                continue
            if not args.write:
                print(json.dumps(candidate, ensure_ascii=False))
                continue
            memory, add_errors = store.add(candidate, scope, source="ingest")
            if add_errors:
                report.skipped_invalid += 1
            elif memory is not None:
                before = len(store.active(scope))
                report.written += 1

    print("\n" + report.render(), file=sys.stderr if not args.write else sys.stdout)
    if not args.write:
        print("\n（dry-run：没有写入任何记录。确认后用 --write）", file=sys.stderr)
    return 0


def _dedupe(candidates: list[dict]) -> list[dict]:
    """同一 key 只留置信度最高的那条。

    实测同一成员会抽出两遍（"称呼"两条），写库时后者覆盖前者，
    但先写低置信再覆盖高置信等于白写一遍，还多两行历史。
    """
    best: dict[str, dict] = {}
    for item in candidates:
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        current = best.get(key)
        if current is None or float(item.get("confidence") or 0) > float(
                current.get("confidence") or 0):
            best[key] = item
    return list(best.values())


def _parse(raw: str) -> list[dict]:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return []
    return [m for m in (data.get("memories") or []) if isinstance(m, dict)]


def _read_token() -> str:
    import glob
    import re

    for path in glob.glob(r"D:\NapCat\config\onebot11_*.json"):
        try:
            match = re.search(r'"token"\s*:\s*"([^"]*)"',
                              Path(path).read_text(encoding="utf-8"))
            if match:
                return match.group(1)
        except OSError:
            continue
    return ""


if __name__ == "__main__":
    sys.exit(main())
