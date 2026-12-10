"""记忆的 MCP 工具：把 search / add / list 收成一个正式接口。

## 为什么用 MCP 而不是让它 grep

之前靠"告诉它文件在哪，自己 grep"——能用，但：

1. 它得知道格式、字段、`superseded_by` 的语义；
2. 它可以绕过校验直接往文件里写，写出非法 kind 或重复记录；
3. 每次都要花一轮工具调用去摸索。

MCP 把读写都收口：**写必须过校验**，**读不用懂格式**。

## 协议（MCP stdio）

一行一条 JSON-RPC 2.0：
- `initialize` → 回 capabilities/serveInfo
- `notifications/initialized` → 不回
- `tools/list` → 三个工具
- `tools/call` → 执行
- `ping` → {}

## 三个工具

| 工具 | 作用 |
|---|---|
| `memory_search` | 按关键词/kind 查活跃记忆 |
| `memory_add` | 写一条（过校验、去重、覆盖旧值） |
| `memory_list` | 按 kind 列当前活跃记忆 |
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .memory import KINDS, MemoryStore

PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "memory_search",
        "description": "在长期记忆里搜索。回答关于用户/项目/偏好之前先查一次。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键词，可空"},
                "kind": {"type": "string", "enum": list(KINDS),
                         "description": "只看某一类，可空"},
                "limit": {"type": "integer", "default": 8},
            },
        },
    },
    {
        "name": "memory_add",
        "description": ("往长期记忆写一条。kind 只能是 "
                        + "/".join(KINDS) + "；同 key 或内容相似会被覆盖。"),
        "inputSchema": {
            "type": "object",
            "required": ["kind", "key", "value"],
            "properties": {
                "kind": {"type": "string", "enum": list(KINDS)},
                "key": {"type": "string", "description": "短标签，<=40 字"},
                "value": {"type": "string", "description": "一句话，<=300 字"},
                "confidence": {"type": "number", "default": 0.6},
            },
        },
    },
    {
        "name": "memory_list",
        "description": "列出当前活跃记忆（按 kind 可过滤）。",
        "inputSchema": {
            "type": "object",
            "properties": {"kind": {"type": "string", "enum": list(KINDS)}},
        },
    },
]


def _ok(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


def _err(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def handle_tool(store: MemoryStore, scope: str, name: str,
                args: dict[str, Any]) -> dict[str, Any]:
    if name == "memory_search":
        query = str(args.get("query") or "")
        limit = int(args.get("limit") or 8)
        items = store.search(scope, query, k=limit)
        kind = str(args.get("kind") or "")
        if kind:
            items = [m for m in items if m.kind == kind]
        if not items:
            return _ok(f"（scope={scope} 没有匹配的记忆）")
        return _ok("\n".join(f"{m.id}\t{m.kind}\t{m.key}\t{m.value}\t"
                             f"conf={m.confidence}" for m in items))

    if name == "memory_add":
        record = {"kind": args.get("kind"), "key": args.get("key"),
                  "value": args.get("value"),
                  "confidence": args.get("confidence", 0.6)}
        memory, errors = store.add(record, scope, source="mcp")
        if errors:
            return _err("写入被拒：" + "；".join(errors))
        return _ok(f"已记录 {memory.id}（{memory.kind}）{memory.key}={memory.value}")

    if name == "memory_list":
        kind = str(args.get("kind") or "")
        items = [m for m in store.active(scope) if not kind or m.kind == kind]
        if not items:
            return _ok("（空）")
        return _ok("\n".join(f"{m.id}\t{m.kind}\t{m.key}\t{m.value}"
                             for m in items))

    return _err(f"未知工具：{name}")


def serve(store: MemoryStore, scope: str,
          stream_in=None, stream_out=None) -> None:
    """stdio 主循环。一行一条 JSON-RPC。"""
    stream_in = stream_in or sys.stdin
    stream_out = stream_out or sys.stdout
    for line in stream_in:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = message.get("method")
        rid = message.get("id")
        params = message.get("params") or {}

        if method == "initialize":
            result = {"protocolVersion": PROTOCOL,
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "eel-memory", "version": "1.0"}}
        elif method in ("notifications/initialized", "initialized"):
            continue                    # 通知不回
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = handle_tool(store, scope, str(params.get("name") or ""),
                                 params.get("arguments") or {})
        else:
            if rid is None:
                continue
            stream_out.write(json.dumps({
                "jsonrpc": "2.0", "id": rid,
                "error": {"code": -32601, "message": f"未知方法 {method}"}},
                ensure_ascii=False) + "\n")
            stream_out.flush()
            continue

        if rid is not None:
            stream_out.write(json.dumps({"jsonrpc": "2.0", "id": rid,
                                         "result": result},
                                        ensure_ascii=False) + "\n")
            stream_out.flush()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--hot-backend", default="auto")
    args = parser.parse_args(argv)

    store = MemoryStore(Path(args.root))
    serve(store, args.scope)
    return 0


if __name__ == "__main__":
    sys.exit(main())
