"""断点续跑：长任务被中断后，从最后一次被接受的改动继续。

长任务的核心难点不是"跑得久"，是**跑一半断了怎么办**。所以事实源必须是
磁盘上的状态（git 仓库 + 轮次日志），不是内存里的变量。

三条规矩：

1. **状态源是 git 仓库**：`store.load()` 给出当前资产，`load_at(sha)` 可回到任意
   历史点；内存只是这一轮的临时工作区。
2. **轮次日志只追加**：每轮一行 JSON，重启时据此判断从第几轮继续，
   而不是靠"重新数一遍"。
3. **中断必须留下痕迹**：异常与 Ctrl-C 都要写一条 `aborted`，否则下次无法分辨
   "跑完了"和"挂了"。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Journal:
    """轮次日志（只追加）。一行一轮。"""

    path: Path
    rows: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    self.rows.append(json.loads(line))
                except json.JSONDecodeError:
                    # 半行（被强杀）不算数，跳过
                    continue

    def append(self, row: dict[str, Any]) -> None:
        row = {**row, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.rows.append(row)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    # ---- 查询 ----
    def last_round(self) -> int:
        """已完成的最大轮次号；没有则 -1。"""
        rounds = [r["round"] for r in self.rows if "round" in r]
        return max(rounds) if rounds else -1

    def accepted(self) -> list[dict[str, Any]]:
        return [r for r in self.rows if r.get("verdict") == "accept"]

    def aborted(self) -> dict[str, Any] | None:
        for row in reversed(self.rows):
            if row.get("event") == "aborted":
                return row
        return None

    def describe(self) -> str:
        last = self.last_round()
        return (f"{len(self.rows)} 条记录，最后一轮 {last}，"
                f"{len(self.accepted())} 次接受"
                + ("，上次中断" if self.aborted() else ""))


def load_state(store):
    """从 git 仓库读当前资产。**空仓要返回 None**，而不是空 AssetSet。

    空 AssetSet 会被当成"有状态"，接着 `assets.roots[0]` 直接 IndexError。
    这个坑在清空状态目录后第一次续跑时踩到。
    """
    try:
        assets = store.load()
    except Exception:
        return None
    if assets is None or not getattr(assets, "roots", None):
        return None
    return assets


def resume_point(journal: Journal) -> int:
    """下一轮该从几开始。"""
    return journal.last_round() + 1
