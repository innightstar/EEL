import io
import os
import re
import subprocess
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

EXE = r"D:\DeepseekHarness\DeepSeek Harness.exe"
BIN = (r"D:\DeepseekHarness\resources\app.asar\dsh\node_modules"
       r"\@deepseek-ai\dsh\lib\bin.js")

env = dict(os.environ)
env["ELECTRON_RUN_AS_NODE"] = "1"
proc = subprocess.run([EXE, BIN, "--profile", "acp", "--dump-config"],
                      capture_output=True, text=True, encoding="utf-8",
                      errors="replace", env=env, timeout=240)
lines = (proc.stdout or "").splitlines()

for i, line in enumerate(lines):
    if line.strip() == "- id: acp":
        print("\n".join(lines[i:i + 14]))
        break
