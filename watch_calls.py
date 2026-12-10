"""高频采样：谁在连 OneBot API（3000）。

用 `netstat -ano` 每 120ms 采一次，记录连到 3000 的进程 PID + 进程名。
比 PowerShell 的 Get-NetTCPConnection 快，能抓住 1 秒内的短连接。
"""

import io
import re
import subprocess
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

DURATION = float(sys.argv[1]) if len(sys.argv) > 1 else 90
names: dict[int, str] = {}
hits: dict[int, int] = {}


def proc_name(pid: int) -> str:
    if pid in names:
        return names[pid]
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    name = out.split(",")[0].strip('"') if out.strip() else "?"
    names[pid] = name
    return name


line_re = re.compile(r":(\d+)\s+\S+\s+ESTABLISHED\s+(\d+)")
deadline = time.time() + DURATION
print(f"采样 {DURATION:.0f}s，每 120ms 一次 …", flush=True)
while time.time() < deadline:
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                         capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or "ESTABLISHED" not in line:
            continue
        local, remote, pid = parts[1], parts[2], parts[-1]
        if remote.endswith(":3000"):
            try:
                pid_int = int(pid)
            except ValueError:
                continue
            hits[pid_int] = hits.get(pid_int, 0) + 1
    time.sleep(0.12)

print("\n连过 3000 的进程：")
if not hits:
    print("  （没抓到）")
for pid, count in sorted(hits.items(), key=lambda kv: -kv[1]):
    print(f"  pid={pid:<7} {proc_name(pid):28s} 命中 {count} 次")
