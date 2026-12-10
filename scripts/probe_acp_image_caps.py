"""试出哪组 (provider, model) 能让 ACP 声明 image: true。

用 `--patch` 覆盖 acp 的配置，不改用户 profile。
"""

import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

EXE = r"D:\DeepseekHarness\DeepSeek Harness.exe"
BIN = (r"D:\DeepseekHarness\resources\app.asar\dsh\node_modules"
       r"\@deepseek-ai\dsh\lib\bin.js")

CANDIDATES = [
    ("deepseek-official", "deepseek-flash"),
    ("deepseek-account", "deepseek-flash"),
    ("deepseek-official", "deepseek-v4-pro"),
    ("deepseek-official", "deepseek-v4-flash"),
]


def probe(provider: str, model: str) -> str:
    patch = Path(tempfile.mkdtemp(prefix="acp-patch-")) / "p.yml"
    patch.write_text(
        f"- id: acp\n  config:\n    provider: {provider}\n    model: {model}\n",
        encoding="utf-8")
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    script = r'''
const { spawn } = require("node:child_process");
const child = spawn(process.env.EXE, [process.env.BIN, "--profile", "acp",
    "--patch", process.env.PATCH], { stdio: ["pipe", "pipe", "pipe"] });
let buf = "";
child.stdout.on("data", (d) => {
  buf += d.toString();
  for (const line of buf.split("\n")) {
    if (!line.trim()) continue;
    try {
      const frame = JSON.parse(line);
      if (frame.result && frame.result.agentCapabilities) {
        console.log(JSON.stringify(frame.result.agentCapabilities.promptCapabilities));
        child.kill();
        process.exit(0);
      }
    } catch (e) {}
  }
});
child.stdin.write(JSON.stringify({jsonrpc:"2.0",id:1,method:"initialize",
  params:{protocolVersion:1,clientCapabilities:{fs:{readTextFile:false,writeTextFile:false}}}}) + "\n");
setTimeout(() => { console.log("TIMEOUT"); child.kill(); process.exit(1); }, 60000);
'''
    env.update({"EXE": EXE, "BIN": BIN, "PATCH": str(patch)})
    proc = subprocess.run([EXE, "-e", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env,
                          timeout=120)
    out = (proc.stdout or "").strip().splitlines()
    return out[-1] if out else f"(无输出) {proc.stderr[:120]}"


for provider, model in CANDIDATES:
    result = probe(provider, model)
    print(f"{provider:20s} {model:22s} -> {result}")
