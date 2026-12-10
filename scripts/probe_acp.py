"""ACP 客户端探针：起 `dsh --profile acp`，逐条试协议，打印真实帧。

目的是**学会线上格式**，不是猜。每一步都把收到的帧原样打印。
"""

import io
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

EXE = os.environ.get("DSH_NODE_EXECUTABLE", r"D:\DeepseekHarness\DeepSeek Harness.exe")
INSTALL = os.environ.get(
    "DSH_INSTALL_DIR",
    r"D:\DeepseekHarness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh")
BIN = str(Path(INSTALL) / "lib" / "bin.js")


class Acp:
    def __init__(self) -> None:
        env = dict(os.environ)
        env["ELECTRON_RUN_AS_NODE"] = "1"
        self.proc = subprocess.Popen(
            [EXE, BIN, "--profile", "acp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", bufsize=1, env=env,
            cwd=tempfile.mkdtemp(prefix="acp-probe-"))
        self.inbox: queue.Queue = queue.Queue()
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if line:
                self.inbox.put(line)

    def _read_err(self) -> None:
        for line in self.proc.stderr:
            line = line.strip()
            if line:
                print("[stderr]", line[:200])

    def send(self, method: str, params: dict, notify: bool = False) -> int | None:
        frame = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self.next_id += 1
            frame["id"] = self.next_id
        self.proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        return None if notify else self.next_id

    def drain(self, seconds: float = 3.0) -> list[dict]:
        out, deadline = [], time.time() + seconds
        while time.time() < deadline:
            try:
                raw = self.inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                out.append(json.loads(raw))
            except json.JSONDecodeError:
                out.append({"raw": raw})
        return out

    def close(self) -> None:
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def show(frames: list[dict], label: str) -> None:
    print(f"\n--- {label}（{len(frames)} 帧）---")
    for f in frames[:8]:
        text = json.dumps(f, ensure_ascii=False)
        print("   ", text[:400] + ("…" if len(text) > 400 else ""))


acp = Acp()
try:
    print("=== 1. initialize ===")
    rid = acp.send("initialize", {
        "protocolVersion": 1,
        "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}},
    })
    time.sleep(2)
    frames = acp.drain(2)
    show(frames, "initialize 回应")

    print("\n=== 2. session/new ===")
    workdir = tempfile.mkdtemp(prefix="acp-ws-")
    rid = acp.send("session/new", {"cwd": workdir, "mcpServers": []})
    frames = acp.drain(6)
    show(frames, "session/new 回应")
    session_id = ""
    for f in frames:
        result = f.get("result") or {}
        if isinstance(result, dict) and result.get("sessionId"):
            session_id = result["sessionId"]
    print("   sessionId =", session_id or "（没拿到）")

    if session_id:
        print("\n=== 3. session/prompt ===")
        acp.send("session/prompt", {
            "sessionId": session_id,
            "prompt": [{"type": "text", "text": "只回答两个字：收到"}],
        })
        frames = acp.drain(120)
        for f in frames:
            method = f.get("method")
            if method == "session/update":
                update = (f.get("params") or {}).get("update") or {}
                kind = update.get("sessionUpdate")
                if kind in ("agent_message_chunk", "agent_thought_chunk"):
                    content = update.get("content") or {}
                    print(f"   [{kind}] {str(content.get('text'))[:80]!r}")
                elif kind:
                    print(f"   [{kind}] {json.dumps(update, ensure_ascii=False)[:140]}")
            elif method == "session/request_permission":
                print("   [权限请求]", json.dumps(f, ensure_ascii=False)[:300])
            elif "result" in f or "error" in f:
                print("   [回应]", json.dumps(f, ensure_ascii=False)[:300])
finally:
    acp.close()
