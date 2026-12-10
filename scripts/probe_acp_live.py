"""实测常驻 ACP：一个进程、两轮对话、看延迟和记忆。"""

import io
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.acpclient import AcpServer, AcpSessions  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="acp-live-"))
server = AcpServer(init_timeout=60)
try:
    t0 = time.time()
    sessions = AcpSessions(server, tmp / "peers")
    print(f"initialize 用时 {time.time() - t0:.1f}s")

    t1 = time.time()
    first = sessions.ask("private-2651208410", "记住一个数字：7。只回答两个字：记下",
                         timeout=180)
    print(f"第一轮 {first.seconds:.1f}s（含建会话）ok={first.ok} stop={first.stop_reason}")
    print(f"  reply={first.text[:60]!r} tokens={first.used_tokens}")

    t2 = time.time()
    second = sessions.ask("private-2651208410", "刚才让你记住的数字是几？只回答数字",
                          timeout=180)
    print(f"第二轮 {second.seconds:.1f}s ok={second.ok} stop={second.stop_reason}")
    print(f"  reply={second.text[:60]!r}")
    print(f"  记得 7：{'是' if '7' in second.text else '否'}")

    third = sessions.ask("group-263735866", "回答一个字：群", timeout=180)
    print(f"另一个 peer：{third.seconds:.1f}s reply={third.text[:30]!r}")
    print(f"  会话数：{len(sessions._map)}  {sessions._map}")

    print("\n结论：")
    print(f"  首轮 {first.seconds:.1f}s，第二轮 {second.seconds:.1f}s"
          f"（同进程，省掉冷启动）")
finally:
    server.close()
    shutil.rmtree(tmp, ignore_errors=True)
