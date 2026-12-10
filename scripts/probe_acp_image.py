"""实测 ACP 接收图片：用 configOptions 里的**原始 value** 切模型。"""

import base64
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from PIL import Image  # noqa: E402

from eel.acpclient import AcpServer  # noqa: E402

buffer = io.BytesIO()
Image.new("RGB", (16, 16), (255, 0, 0)).save(buffer, format="PNG")
b64 = base64.b64encode(buffer.getvalue()).decode()

server = AcpServer(init_timeout=90)
try:
    session = server.call("session/new", {"cwd": tempfile.mkdtemp(),
                                          "mcpServers": []}, timeout=120)
    sid = session["sessionId"]

    options = {}
    for option in session.get("configOptions") or []:
        if option.get("id") == "model":
            for group in option.get("options") or []:
                for item in group.get("options") or []:
                    options[str(item.get("name"))] = item.get("value")
    print("可选模型：")
    for name, value in options.items():
        print(f"  {name:22s} {value!r}")

    def try_prompt(label: str) -> None:
        payload = {"sessionId": sid, "prompt": [
            {"type": "text", "text": "这张图是什么颜色？只回答颜色"},
            {"type": "image", "mimeType": "image/png", "data": b64},
        ]}
        try:
            result = server.call("session/prompt", payload, timeout=180)
            print(f"  {label}: prompt 接受，stop={result.get('stopReason')}")
        except Exception as exc:
            print(f"  {label}: prompt 被拒：{str(exc)[:220]}")

    print("\n默认模型下发图：")
    try_prompt("默认")

    target = next((v for k, v in options.items() if "pro" in k.lower()), "")
    if target:
        try:
            server.call("session/set_config_option",
                        {"sessionId": sid, "configId": "model", "value": target},
                        timeout=60)
            print(f"\n切到 pro（value={target!r}）后再发图：")
            try_prompt("pro")
        except Exception as exc:
            print("切模型失败：", str(exc)[:200])
finally:
    server.close()
