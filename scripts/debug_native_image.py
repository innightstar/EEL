"""直接复现 native image 路径的异常。"""

import io
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.acpclient import AcpBackedChat, AcpServer, AcpSessions  # noqa: E402
from eel.onebot import parse_event  # noqa: E402

patch = ROOT / "specs" / "acp-image.patch.yml"
print("patch:", patch, patch.exists())

server = AcpServer(init_timeout=90, patch=patch)
print("image_supported:", server.image_supported)
try:
    sessions = AcpSessions(server, Path(tempfile.mkdtemp(prefix="native-")))
    chat = AcpBackedChat("probe", sessions)
    image = ROOT / "runs" / "qq-bot" / "media" / "3bb9acbaada8.png"
    print("图片存在:", image.exists())
    event = {"post_type": "message", "message_type": "private",
             "user_id": 2651208410, "self_id": 242649208,
             "message_id": 1, "sender": {"nickname": "测试"},
             "message": [{"type": "text", "data": {"text": "这张图什么颜色？"}},
                         {"type": "image", "data": {"local": str(image)}}]}
    incoming = parse_event(event)
    incoming.segments[1]["data"]["local"] = str(image)   # parse_event 不带 local
    out = chat.say(incoming)
    print("reply:", str(out.get("reply"))[:200])
except Exception:
    traceback.print_exc()
finally:
    server.close()
