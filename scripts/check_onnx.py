import io
import sys
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

candidates = [
    "https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx",
    "https://hf-mirror.com/Xenova/bge-small-zh-v1.5/resolve/main/tokenizer.json",
    "https://www.modelscope.cn/models/Xenova/bge-small-zh-v1.5/resolve/master/onnx/model.onnx",
    "https://www.modelscope.cn/models/Qdrant/bge-small-zh-v1.5/resolve/master/model.onnx",
    "https://www.modelscope.cn/models/BAAI/bge-reranker-base/resolve/master/onnx/model.onnx",
]
for url in candidates:
    try:
        request = urllib.request.Request(
            url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=20) as resp:
            print(url.split("//")[1][:70], "=>", resp.status,
                  resp.headers.get("Content-Length"))
    except Exception as exc:
        print(url.split("//")[1][:70], "=>", type(exc).__name__,
              str(exc)[:40])
