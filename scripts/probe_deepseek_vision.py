"""直接问 DeepSeek API：模型接不接受图片输入。"""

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
Image.new("RGB", (16, 16), (255, 0, 0)).save(buffer, format="PNG")
b64 = base64.b64encode(buffer.getvalue()).decode()

home = Path(os.environ.get("DSH_HOME", Path.home() / ".dsh"))
key = ""
env_file = home / ".env"
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.startswith("DEEPSEEK_API_KEY="):
            key = line.split("=", 1)[1].strip()

for model in ("deepseek-flash", "deepseek-v4-pro"):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "这张图是什么颜色？只回答颜色"},
            {"type": "image_url",
             "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]}],
        "max_tokens": 30,
    }
    req = urllib.request.Request(
        "https://api.deepseek.com/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"authorization": f"Bearer {key}",
                 "content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        content = data["choices"][0]["message"]["content"]
        print(f"✅ {model}: {str(content)[:80]!r}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        print(f"❌ {model}: HTTP {exc.code} {detail}")
    except Exception as exc:
        print(f"❌ {model}: {type(exc).__name__} {exc}")
