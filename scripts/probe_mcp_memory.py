"""本地验 MCP 协议：起服务、走 initialize → tools/list → tools/call。"""

import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

root = Path(tempfile.mkdtemp(prefix="mcp-mem-"))
proc = subprocess.Popen(
    [sys.executable, "-u", "-m", "eel.mcp_memory",
     "--root", str(root), "--scope", "test:1"],
    cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
    bufsize=1)


def rpc(method: str, params: dict | None = None, rid: int | None = 1):
    payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if rid is not None:
        payload["id"] = rid
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()
    if rid is None:
        return None
    line = proc.stdout.readline()
    return json.loads(line) if line.strip() else None


print("initialize:", json.dumps(rpc("initialize", {
    "protocolVersion": "2024-11-05", "capabilities": {},
    "clientInfo": {"name": "probe", "version": "0"}}), ensure_ascii=False)[:200])

rpc("notifications/initialized", rid=None)

tools = rpc("tools/list", rid=2)
names = [t["name"] for t in (tools.get("result") or {}).get("tools", [])]
print("tools:", names)

added = rpc("tools/call", {"name": "memory_add", "arguments": {
    "kind": "fact", "key": "项目", "value": "夜航，用 Rust 写的",
    "confidence": 0.9}}, rid=3)
print("add:", json.dumps(added, ensure_ascii=False)[:200])

bad = rpc("tools/call", {"name": "memory_add", "arguments": {
    "kind": "乱写", "key": "x", "value": "y"}}, rid=4)
print("非法 kind:", json.dumps(bad, ensure_ascii=False)[:200])

found = rpc("tools/call", {"name": "memory_search",
                           "arguments": {"query": "Rust"}}, rid=5)
print("search:", json.dumps(found, ensure_ascii=False)[:240])

listed = rpc("tools/call", {"name": "memory_list",
                            "arguments": {"kind": "fact"}}, rid=6)
print("list:", json.dumps(listed, ensure_ascii=False)[:200])

proc.terminate()
proc.wait(timeout=10)
print("退出码:", proc.returncode)
err = (proc.stderr.read() or "").strip()
if err:
    print("stderr:", err[:300])
