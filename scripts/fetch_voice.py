"""下载本地语音识别运行时与模型（ModelScope / 清华镜像）。

用法：
    python scripts/fetch_voice.py            # wheel + 模型
    python scripts/fetch_voice.py --wheel    # 只下 wheel
    python scripts/fetch_voice.py --model    # 只下模型
    python scripts/fetch_voice.py --pyaudio  # 只下麦克风采集用的 PyAudio

首次安装运行时（一次性）：
    python scripts/fetch_voice.py --wheel
    python -m pip install --no-deps \
        runs/wheels/sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl
    python scripts/fetch_voice.py --model
    python scripts/fetch_voice.py --pyaudio
    python -m pip install --no-deps \
        runs/wheels/PyAudio-0.2.14-cp312-cp312-win_amd64.whl

神经 TTS（可选；默认 edge-tts，失败回退 SAPI）：
    python -m pip install -i https://mirrors.aliyun.com/pypi/simple edge-tts

文件：
    runs/wheels/sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl
    runs/wheels/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25.tar.bz2
    models/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25/
    runs/wheels/PyAudio-0.2.14-cp312-cp312-win_amd64.whl
"""

from __future__ import annotations

import argparse
import io
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHEEL_DIR = ROOT / "runs" / "wheels"
MODEL_ROOT = ROOT / "models"
WHEEL_URL = (
    "https://mirrors.aliyun.com/pypi/packages/3a/a0/"
    "496e2d83b04c884fe992bcccce93fc586b11769de85df724111fac96cfec/"
    "sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl")
MODEL_NAME = "sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25"
MODEL_URL = (
    "https://www.modelscope.cn/models/csukuangfj/asr-models/resolve/master/"
    + MODEL_NAME + ".tar.bz2")
MODEL_SIZE = 520516278
PYAUDIO_URL = (
    "https://mirrors.aliyun.com/pypi/packages/b0/6a/"
    "d25812e5f79f06285767ec607b39149d02aa3b31d50c2269768f48768930/"
    "PyAudio-0.2.14-cp312-cp312-win_amd64.whl")
PYAUDIO_SIZE = 164126


def fetch(url: str, target: Path, expected: int = 0) -> bool:
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = target.stat().st_size if target.exists() else 0
    if expected and existing == expected:
        print("already complete:", target.name, existing, flush=True)
        return True
    headers = {"User-Agent": "Mozilla/5.0"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
        print("resume", target.name, "from", existing, flush=True)
    print("download", url, flush=True)
    started = time.time()
    last_report = 0
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=60) as resp:
            status = getattr(resp, "status", 200)
            if existing and status == 200:
                print("  server ignored Range; restarting", flush=True)
                existing = 0
            done = existing
            with target.open("ab" if existing else "wb") as fh:
                while True:
                    chunk = resp.read(1024 * 512)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    now = time.time()
                    if now - last_report >= 10:
                        print(f"  {done // 1024} KB {now - started:.0f}s",
                              flush=True)
                        last_report = now
    except Exception as exc:
        print("FAILED", type(exc).__name__, str(exc)[:200], flush=True)
        return False
    size = target.stat().st_size
    if expected and size != expected:
        print("SIZE MISMATCH", size, "expected", expected, flush=True)
        return False
    print("done", target.name, size, f"{time.time() - started:.0f}s",
          flush=True)
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel", action="store_true")
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--pyaudio", action="store_true")
    args = parser.parse_args()
    any_flag = args.wheel or args.model or args.pyaudio
    do_wheel = args.wheel or not any_flag
    do_model = args.model or not any_flag
    do_pyaudio = args.pyaudio or not any_flag

    if do_wheel:
        if not fetch(WHEEL_URL, WHEEL_DIR /
                     "sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl"):
            return 1
    if do_pyaudio:
        if not fetch(PYAUDIO_URL, WHEEL_DIR /
                     "PyAudio-0.2.14-cp312-cp312-win_amd64.whl",
                     PYAUDIO_SIZE):
            return 1
    if do_model:
        archive = WHEEL_DIR / (MODEL_NAME + ".tar.bz2")
        if not fetch(MODEL_URL, archive, MODEL_SIZE):
            return 1
        dest = MODEL_ROOT / MODEL_NAME
        if not dest.exists() or not any(dest.glob("*.onnx")):
            print("extract", archive.name, flush=True)
            with tarfile.open(archive, "r:bz2") as tar:
                tar.extractall(MODEL_ROOT)
        print("model:", dest, "exists", dest.exists(), flush=True)
        if dest.exists():
            for item in sorted(dest.rglob("*"))[:20]:
                print("  ", item.relative_to(dest), item.stat().st_size
                      if item.is_file() else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
