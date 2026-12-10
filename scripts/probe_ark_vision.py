"""试出 ARK 上可用的视觉模型 id，并验证它能读图。"""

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
Image.new("RGB", (64, 64), (255, 0, 0)).save(buffer, format="PNG")
png_b64 = base64.b64encode(buffer.getvalue()).decode()

key = os.environ.get("ARK_API_KEY") or ""
if not key:
    raise SystemExit("没有 ARK_API_KEY")

URL = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
CANDIDATES = [
    "doubao-1.5-vision-pro-32k",
    "doubao-vision-pro-32k",
    "doubao-1.5-vision-lite",
    "doubao-seed-1.6",
    "doubao-1.6-vision",
]

for model in CANDIDATES:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "这张图是什么颜色？只回答颜色"},
            {"type": "image_url",
             "image_url": {"url": f"data:image/png;base64,{png_b64}"}},
        ]}],
        "max_tokens": 40,
    }
    req = urllib.request.Request(
        URL, data=json.dumps(payload).encode(),
        headers={"authorization": f"Bearer {key}",
                 "content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        content = data["choices"][0]["message"]["content"]
        print(f"✅ {model}: {str(content)[:80]!r}")
        break
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:160]
        print(f"❌ {model}: HTTP {exc.code} {body}")
    except Exception as exc:
        print(f"❌ {model}: {type(exc).__name__} {exc}")
