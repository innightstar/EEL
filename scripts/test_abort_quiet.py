"""验证：客户端中途断开不再刷 traceback。"""

import io
import socket
import sys
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

LOG = Path("runs/bot.err.log")
before = LOG.stat().st_size if LOG.exists() else 0
before_text = LOG.read_text(encoding="utf-8", errors="replace") if LOG.exists() else ""

# 连上就断：模拟健康检查超时
for _ in range(5):
    sock = socket.create_connection(("127.0.0.1", 8080), timeout=2)
    sock.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
    sock.close()                       # 不读响应直接断
    time.sleep(0.1)

time.sleep(1.0)
after_text = LOG.read_text(encoding="utf-8", errors="replace")
new = after_text[len(before_text):]
print("新增日志字节：", len(new.encode()))
print("新增里有 10053：", "10053" in new)
print("新增里有 Traceback：", "Traceback" in new)
if new.strip():
    print("新增内容：")
    for line in new.strip().splitlines()[-6:]:
        print("   ", line[:160])

# 再确认服务还活着
import urllib.request

with urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=5) as resp:
    print("\n健康检查：", resp.read().decode()[:120])
