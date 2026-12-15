"""从 ModelScope 下载 bge-small-zh-v1.5 的 ONNX 文件（绕开 HF 封锁）。

保存到 models/bge-small-zh-v1.5/（不提交 git，见 .gitignore）。
"""

import io
import sys
import urllib.request
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")

BASE = "https://www.modelscope.cn/models/Xenova/bge-small-zh-v1.5/resolve/master/"
TARGET = Path("models/bge-small-zh-v1.5")
FILES = ["onnx/model.onnx", "tokenizer.json", "config.json"]


def main() -> int:
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        target = TARGET / name.split("/")[-1]
        if target.exists() and target.stat().st_size > 1000:
            print(f"已存在：{target}（{target.stat().st_size // 1024} KB）")
            continue
        url = BASE + name
        print(f"下载 {url}", flush=True)
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=900) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                with target.open("wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                print(f"完成 {target.name}：{done // 1024} KB"
                      + (f" / {total // 1024} KB" if total else ""))
        except Exception as exc:
            print(f"失败 {name}：{type(exc).__name__}: {str(exc)[:80]}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
