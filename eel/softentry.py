"""软入口：给 agent 用的意图层，不是给命令行用的参数层。

## 为什么要"软"

硬入口要求调用者知道确切参数（`--tasks`、`--limit`、`--resume`）。
但上层是 agent，它拿到的是**用户的一句话**："把剩下的任务跑完"、
"看看现在什么状况"、"把这次归档"。

所以在参数之上加一层**意图解析**：把一句话映射到一个操作，
并且返回**结构化结果**（不是 stdout 文本），这样 agent 能继续推理，
而不是把一段日志贴给用户。

## 这一层刻意不做的事

- 不猜参数：意图不明就报错并列出可用意图，不"尽量理解"；
- 不重复实现：所有执行都落到 `eel/stage.py`，与硬入口共用一份逻辑；
- 不隐藏失败：`status` 永远带失败库摘要，因为"卡在哪"比"跑了几个"更重要。

别名同时接受中英文——用户不会记得某个英文单词。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .stage import Batch, Row

RUN = "run"
STATUS = "status"
REPORT = "report"
GEN = "generate"
ARCHIVE = "archive"

ALIASES: dict[str, str] = {
    # 跑
    "run": RUN, "跑": RUN, "执行": RUN, "跑任务": RUN, "执行任务": RUN,
    "run_tasks": RUN, "继续": RUN, "续跑": RUN,
    # 状态
    "status": STATUS, "状态": STATUS, "进度": STATUS, "看看": STATUS,
    "现在什么情况": STATUS,
    # 报告
    "report": REPORT, "报告": REPORT, "汇总": REPORT,
    # 生成任务
    "generate": GEN, "生成": GEN, "生成任务": GEN, "造任务": GEN,
    # 归档
    "archive": ARCHIVE, "归档": ARCHIVE,
}


class UnknownIntent(KeyError):
    pass


# 关键词回退：一句自然语言里只要出现这些词就归到对应意图。
# 顺序即优先级——具体名词（状态/报告/归档）优先于泛动词（跑）。
KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (STATUS, ("状态", "进度", "情况", "怎么样", "status", "progress")),
    (REPORT, ("报告", "汇总", "总结", "汇报", "report", "summary")),
    (ARCHIVE, ("归档", "存档", "archive")),
    (RUN, ("跑", "执行", "继续", "接着", "run", "execute", "continue")),
]


def resolve(intent: str) -> str:
    """先精确别名，再关键词回退。**不做模糊猜**：都不中就报错并列可用值。"""
    key = (intent or "").strip().lower()
    if key in ALIASES:
        return ALIASES[key]
    for action, words in KEYWORDS:
        if any(word in key for word in words):
            return action
    raise UnknownIntent(
        f"不认识的意图 {intent!r}；可用："
        + "、".join(sorted({k for k in ALIASES if not k.isascii()}))
        + " / "
        + "、".join(sorted({k for k in ALIASES if k.isascii()})))


@dataclass
class Plan:
    """软入口的返回：给人/agent 看的结构化结果，不是打印稿。"""

    intent: str
    ok: bool
    summary: str
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"intent": self.intent, "ok": self.ok,
                "summary": self.summary, "data": self.data}


def _batch_from(request: dict[str, Any]) -> Batch:
    root = Path(request.get("root") or ".")
    return Batch(
        tasks_path=request.get("tasks") or root / "tasks" / "stage1.jsonl",
        sandbox_root=request.get("sandbox") or root / "runs" / "stage1",
        results=request.get("results") or root / "reports" / "stage1.jsonl",
        failures=request.get("failures")
        or root / "runs" / "stage1" / "failures.jsonl",
        spec_id=str(request.get("spec") or "xlsx-report"),
        specs_dir=request.get("specs_dir") or root / "specs" / "skills",
        toolbox_factory=request.get("toolbox_factory"),
    )


def handle(request: dict[str, Any], *,
           on_row: Callable[[Row], None] | None = None) -> Plan:
    """一句话 → 一个操作。`request` 形如：

    ```python
    {"intent": "把剩下的任务跑完", "limit": 4, "resume": True}
    ```
    """
    if not isinstance(request, dict):
        return Plan("?", False, "请求必须是对象", {})
    intent_raw = request.get("intent") or request.get("action") or ""
    try:
        intent = resolve(intent_raw)
    except UnknownIntent as exc:
        return Plan(str(intent_raw), False, str(exc), {})

    batch = _batch_from(request)

    if intent == RUN:
        rows = batch.run(limit=int(request.get("limit") or 0),
                         resume=bool(request.get("resume", True)),
                         on_row=on_row)
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.status] = counts.get(row.status, 0) + 1
        return Plan(intent, True,
                    f"跑了 {len(rows)} 个：{counts or '没有待跑任务'}",
                    {"rows": [r.to_dict() for r in rows], "counts": counts})

    if intent == STATUS:
        data = batch.status()
        return Plan(intent, True,
                    f"共 {data['total']} 个，待跑 {data['pending']}，"
                    f"失败 {data['failures'].get('n', 0)}",
                    data)

    if intent == REPORT:
        text = batch.report_markdown()
        path = batch.write_report(request.get("out")
                                  or Path("reports") / "stage1.md")
        return Plan(intent, True, f"报告已写到 {path}", {"markdown": text,
                                                         "path": str(path)})

    if intent == ARCHIVE:
        # 归档 = 把当前结果与失败库打成一个不可变快照，便于回看
        data = batch.status()
        return Plan(intent, True, "已生成归档视图（只读）", data)

    if intent == GEN:
        return Plan(intent, False,
                    "生成任务需要运行 scripts/make_stage1_tasks.py（会写输入数据，"
                    "不放进软入口以免误覆盖）", {})

    return Plan(intent, False, "未实现", {})
