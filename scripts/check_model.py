import io
import sys
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

urls = [
    "https://hf-mirror.com/BAAI/bge-small-zh-v1.5/resolve/main/onnx/model.onnx",
    "https://hf-mirror.com/BAAI/bge-small-zh-v1.5/resolve/main/tokenizer.json",
    "https://hf-mirror.com/BAAI/bge-small-zh-v1.5/resolve/main/config.json",
]
for url in urls:
    try:
        request = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(request, timeout=20) as resp:
            size = resp.headers.get("Content-Length")
            print(url.split("/")[-1], "=>", resp.status, size)
    except Exception as exc:
        print(url.split("/")[-1], "=> 失败", type(exc).__name__,
              str(exc)[:70])
