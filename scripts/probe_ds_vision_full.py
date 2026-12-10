"""看 DeepSeek 对图片输入的完整响应（content 为空，要弄清是"看不见"还是"拒绝"）。"""

import base64
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from PIL import Image  # noqa: E402

buffer = io.BytesIO()
Image.new("RGB", (32, 32), (255, 0, 0)).save(buffer, format="PNG")
b64 = base64.b64encode(buffer.getvalue()).decode()

home = Path(os.environ.get("DSH_HOME", Path.home() / ".dsh"))
key = ""
for line in (home / ".env").read_text(encoding="utf-8").splitlines():
    if line.startswith("DEEPSEEK_API_KEY="):
        key = line.split("=", 1)[1].strip()

payload = {
    "model": "deepseek-flash",
    "messages": [{"role": "user", "content": [
        {"type": "text", "text": "如果你能看到图片，回答图片的主色；看不到就说「看不到」。只回一句话。"},
        {"type": "image_url",
         "image_url": {"url": f"data:image/png;base64,{b64}"}},
    ]}],
    "max_tokens": 60,
}
req = urllib.request.Request(
    "https://api.deepseek.com/chat/completions",
    data=json.dumps(payload).encode(),
    headers={"authorization": f"Bearer {key}",
             "content-type": "application/json"}, method="POST")
with urllib.request.urlopen(req, timeout=90) as resp:
    data = json.loads(resp.read().decode())

print(json.dumps(data, ensure_ascii=False, indent=2)[:1500])
