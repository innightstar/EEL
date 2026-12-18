"""NapCat → Agent 之间的增量灾备（WAL / 收件箱）。

为什么还需要它：gate-history 只保证"群聊上下文"落盘，ACP 会话由 DSH 保证，
但**一条已经到达 bot、还没被 Agent 处理完**的消息仍然只在内存里。
进程此刻被杀（关机/崩溃），这条消息就没了——NapCat 不会重发。

语义：

1. 允许的消息到达时，先把**原始事件**追加写 `inbox-wal.jsonl`（含 fsync）
2. Agent 处理完、记忆已写入 L3 后，`ack` 掉这一条
3. 所有消息都 ack 后文件被清空——它不是长期日志，只是未完成消息的容灾备份
4. 重启时 `pending()` 里的消息按到达顺序重放；只有处理成功的才会被 ack

文件格式（JSONL）：

    {"id": "group:123:456", "ts": 1734..., "event": {...}}
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any


class InboxWAL:
    """未完成消息的增量磁盘备份。线程安全（HTTP 线程会并发写）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ---- 内部 ----
    def _pending_locked(self) -> dict[str, dict[str, Any]]:
        pending: dict[str, dict[str, Any]] = {}
        if not self.path.exists():
            return pending
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return pending
        for line in lines:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict) or "id" not in item:
                continue
            if isinstance(item.get("event"), dict):
                pending[str(item["id"])] = item
        return pending

    def _write_locked(self, pending: dict[str, dict[str, Any]]) -> None:
        """原子重写文件：只保留未 ack 的条目；空则清空。"""
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            for item in pending.values():
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    # ---- 对外 ----
    def append(self, key: str, event: dict[str, Any]) -> None:
        """追加一条未完成消息（写盘 + fsync 后才返回）。"""
        item = {"id": key, "ts": time.time(), "event": event}
        line = json.dumps(item, ensure_ascii=False) + "\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())

    def pending(self) -> list[dict[str, Any]]:
        """按到达顺序返回未 ack 的消息。"""
        with self._lock:
            return list(self._pending_locked().values())

    def ack(self, key: str) -> None:
        """消息的记忆已落盘：删掉这一条；全部完成时文件清空。"""
        with self._lock:
            pending = self._pending_locked()
            pending.pop(str(key), None)
            self._write_locked(pending)

    def count(self) -> int:
        return len(self.pending())

    def clear(self) -> None:
        with self._lock:
            self._write_locked({})
