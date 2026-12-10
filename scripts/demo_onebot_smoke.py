"""冒烟：起一个假 OneBot 桥 + 上报接收器，端到端走一条消息。

不做真实 QQ，只验证"事件进 → 会话记 → 回复出"这条链在这个脚本里是通的。
"""

import io
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.chat import ChatSession  # noqa: E402
from eel.chatmem import FileHot  # noqa: E402
from eel.onebot import Bot, OneBotClient, serve_http  # noqa: E402
from eel.workspace import Workspace  # noqa: E402


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    import shutil
    import tempfile

    tmp = Path(tempfile.mkdtemp())
    sent = []

    class Bridge(BaseHTTPRequestHandler):
        def do_POST(self):                      # noqa: N802
            n = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(n).decode() or "{}")
            sent.append({"path": self.path, "body": body})
            payload = b'{"status":"ok","retcode":0,"data":{}}'
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            return

    bridge = HTTPServer(("127.0.0.1", 0), Bridge)
    threading.Thread(target=bridge.serve_forever, daemon=True).start()

    cold = Workspace(tmp / "cold")
    hot = FileHot(tmp / "hot.jsonl")
    sessions = {}

    def factory(incoming):
        key = (incoming.scope, incoming.peer_id)
        if key not in sessions:
            sessions[key] = ChatSession(
                f"{key[0]}-{key[1]}", cold, hot,
                lambda p: "收到：" + p.splitlines()[-1][:20])
        return sessions[key]

    bot = Bot(OneBotClient(f"http://127.0.0.1:{bridge.server_address[1]}"),
              factory)
    receiver = HTTPServer(("127.0.0.1", 0), None)
    port = receiver.server_address[1]
    receiver.server_close()

    # 直接喂一条事件给 bot（等价于桥上报表）
    event = {"post_type": "message", "message_type": "private",
             "user_id": 42, "self_id": 1, "message_id": 1001,
             "raw_message": "帮我看看分级记忆现在什么情况"}
    out = bot.handle(event)
    print(f"→ 回复：{out.get('reply')}")
    print(f"→ 发往桥：{sent[-1]['path']}  {sent[-1]['body']}")

    # 再喂一条重复的，验证去重
    dup = bot.handle(event)
    print(f"→ 重复消息：{dup.get('skipped')}")

    print(f"→ 统计：{bot.stats()}")
    print(f"→ 会话数：{len(sessions)}，该会话轮次："
          f"{len(sessions[('private', 42)].memory.turns)}")
    print(f"→ L3 落盘：{sorted(str(p.relative_to(tmp)) for p in tmp.rglob('*.json'))[:3]}")

    bridge.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
