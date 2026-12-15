import io
import sys
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

for url in ("https://api.deepseek.com", "https://pypi.org/simple/",
            "https://huggingface.co", "https://hf-mirror.com",
            "https://www.modelscope.cn"):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            print(url, "=>", resp.status)
    except Exception as exc:
        print(url, "=> 不可达", type(exc).__name__, str(exc)[:60])
