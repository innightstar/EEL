"""确认 content 非空（把 max_tokens 放大）。"""

import base64
import io
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from PIL import Image  # noqa: E402

buffer = io.BytesIO()
Image.new("RGB", (32, 32), (0, 0, 255)).save(buffer, format="PNG")
b64 = base64.b64encode(buffer.getvalue()).decode()

key = ""
for line in (Path(os.environ.get("DSH_HOME", Path.home() / ".dsh")) / ".env"
             ).read_text(encoding="utf-8").splitlines():
    if line.startswith("DEEPSEEK_API_KEY="):
        key = line.split("=", 1)[1].strip()

payload = {
    "model": "deepseek-flash",
    "messages": [{"role": "user", "content": [
        {"type": "text", "text": "用两句话描述这张图：主色、有没有文字。"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
    ]}],
    "max_tokens": 800,
}
req = urllib.request.Request(
    "https://api.deepseek.com/chat/completions",
    data=json.dumps(payload).encode(),
    headers={"authorization": f"Bearer {key}",
             "content-type": "application/json"}, method="POST")
with urllib.request.urlopen(req, timeout=90) as resp:
    data = json.loads(resp.read().decode())

choice = data["choices"][0]
print("finish_reason:", choice.get("finish_reason"))
print("content:", repr((choice["message"].get("content") or "")[:200]))
print("reasoning:", repr((choice["message"].get("reasoning_content") or "")[:200]))
print("usage:", data.get("usage"))
