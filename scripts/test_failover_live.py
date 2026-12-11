"""故障转移实测：杀掉 Redis 主，看哨兵（Redis + EEL）是否都活下来。

步骤：
1. 记录当前主；
2. 杀掉主进程；
3. 等 Redis Sentinel 提升从库；
4. 验证应用侧（FailoverRedis）能写能读，主地址已变；
5. 验证 EEL 哨兵仍能投票（key 能写）。
"""

import io
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.redis_failover import FailoverRedis  # noqa: E402

CLI = r"D:\Redis\redis-cli.exe"
SENTINELS = [("127.0.0.1", 26379), ("127.0.0.1", 26380)]


def sentinel_master(port: int = 26379) -> str:
    out = subprocess.run([CLI, "-p", str(port), "sentinel",
                          "get-master-addr-by-name", "eel-master"],
                         capture_output=True, text=True, timeout=30).stdout
    return " ".join(out.split())


print("=" * 72)
before = sentinel_master()
print("切换前主：", before)

store = FailoverRedis(SENTINELS)
print("应用侧主地址：", store.master_address())
store.put("probe:failover", {"n": 1}, ttl_s=120)
print("写一笔：", store.get("probe:failover"))

print("\n--- 杀掉 Redis 主（仅 6379 进程）---")
killed = False
proc = subprocess.run(
    ["powershell", "-NoProfile", "-Command",
     "Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'redis-server' "
     "} | ForEach-Object { $_.ProcessId }"],
    capture_output=True, text=True, timeout=30)
for pid in proc.stdout.split():
    if not pid.strip().isdigit():
        continue
    # 只杀 6379 那个（看命令行里没有 replica.conf）
    detail = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"(Get-CimInstance Win32_Process -Filter \"ProcessId={pid}\").CommandLine"],
        capture_output=True, text=True, timeout=30).stdout
    if "replica.conf" in detail:
        continue
    subprocess.run(["taskkill", "/PID", pid.strip(), "/F"],
                   capture_output=True, timeout=20)
    print("已杀主进程 pid=", pid.strip())
    killed = True

if not killed:
    print("没找到主进程，中止")

print("\n--- 等 Redis Sentinel 提升从库 ---")
for i in range(30):
    time.sleep(2)
    current = sentinel_master()
    if current != before and "6380" in current:
        print(f"第 {i * 2}s 完成切换：", current)
        break
    print(f"  {i * 2}s: 仍是 {current}")
else:
    print("切换没完成（30 次检查）")

print("\n--- 应用侧验证 ---")
for attempt in range(5):
    try:
        print("主地址：", store.master_address())
        store.put("probe:failover2", {"n": 2}, ttl_s=120)
        print("新写入：", store.get("probe:failover2"))
        print("旧数据还在吗：", store.get("probe:failover"))
        break
    except Exception as exc:
        print(f"  第 {attempt + 1} 次失败：{type(exc).__name__}: {exc}")
        time.sleep(3)

print("\n--- EEL 哨兵是否还能写仲裁键 ---")
try:
    from eel.sentinel import SentinelStore

    es = SentinelStore(SENTINELS)
    es.set_ex("sentinel:probe:failover", "1", 30)
    print("仲裁键可写：", es.get("sentinel:probe:failover"))
    es.delete("sentinel:probe:failover")
except Exception as exc:
    print("仲裁键写失败：", type(exc).__name__, exc)
