"""语音：入站转写 + 出站合成。

- 入站：NapCat 的 `get_record` 把 QQ 语音（silk）转成 wav，
  本机 sherpa-onnx 的 FireRed ASR2 CTC int8 模型转写为文字。
- 出站：Windows SAPI（zh-CN Microsoft Huihui）合成 wav，
  经 NapCat 的 record 消息段发送（NapCat 负责转 silk）。

模型/运行时通过 scripts/fetch_voice.py 下载，均不进 git。
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = (ROOT / "models" /
             "sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25")
TTS_SCRIPT = ROOT / "scripts" / "sapi_tts.ps1"
DEFAULT_TTS_VOICE = "Microsoft Huihui Desktop"
MAX_TTS_CHARS = 160


def _ort_dll_dir() -> Path | None:
    """Windows 的 system32 里有一个旧的 onnxruntime.dll（1.17），
    sherpa 的 pyd 用 LoadLibrary("onnxruntime.dll") 会先撞上它。
    把 Python 环境里 onnxruntime 的 capi 目录放到 PATH 前面并用
    add_dll_directory 注册，让它加载新的 ORT。
    """
    spec = importlib.util.find_spec("onnxruntime")
    if spec is None or not spec.origin:
        return None
    capi = Path(spec.origin).resolve().parent / "capi"
    return capi if capi.exists() else None


def _prepare_ort() -> None:
    capi = _ort_dll_dir()
    if capi is None:
        return
    os.environ["PATH"] = str(capi) + os.pathsep + os.environ.get("PATH", "")
    try:
        os.add_dll_directory(str(capi))
    except (AttributeError, OSError):
        pass


def read_wav_16k(path: str | Path) -> np.ndarray:
    """读 wav，混成单声道、16k、float32 [-1,1]。"""
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        rate = handle.getframerate()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"不支持的采样位宽：{width}")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        n = int(len(samples) * 16000 / rate)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        old_x = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
        new_x = np.linspace(0.0, 1.0, num=n, endpoint=False)
        samples = np.interp(new_x, old_x, samples).astype(np.float32)
    return samples.astype(np.float32)


_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", flags=re.UNICODE)


def tts_text(text: str, max_chars: int = MAX_TTS_CHARS) -> str:
    """把回复变成适合朗读的短文本；太长/太空则返回空串（调用方回退文本）。"""
    text = str(text or "")
    text = re.sub(r"```.*?```", "（代码略）", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"https?://\S+", "链接", text)
    text = re.sub(r"\[\[\s*不回\s*\]\]|\[\[向?语音\]\]", "", text)
    text = re.sub(r"\*\*|__|\*|_|~~|#+|>+|^\s*[-+•]\s*", "", text,
                  flags=re.M)
    text = _EMOJI.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 1 or len(text) > max_chars:
        return ""
    return text


def clean_transcript(text: str) -> str:
    """去掉 ASR 的特殊标记（如 FireRed 的 <sil>/<unk>），压缩空白。"""
    text = re.sub(r"<sil>|<unk>", " ", str(text or ""), flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


class Speech:
    """本地语音引擎：懒加载 ASR 模型；TTS 调 PowerShell/SAPI。"""

    def __init__(self, model_dir: str | Path | None = None,
                 tts_voice: str = DEFAULT_TTS_VOICE,
                 num_threads: int = 4) -> None:
        self.model_dir = Path(model_dir or os.environ.get("EEL_VOICE_MODEL")
                              or MODEL_DIR)
        self.tts_voice = tts_voice or DEFAULT_TTS_VOICE
        self.num_threads = num_threads
        self._recognizer = None
        self._lock = threading.RLock()
        self._tts_lock = threading.Lock()

    @property
    def model_available(self) -> bool:
        return bool(self._model_path())

    def _model_path(self) -> Path | None:
        for name in ("model.int8.onnx", "model.onnx"):
            path = self.model_dir / name
            if path.exists():
                return path
        return None

    def _ensure_recognizer(self):
        with self._lock:
            if self._recognizer is not None:
                return self._recognizer
            model = self._model_path()
            if model is None:
                raise RuntimeError(f"找不到 ASR 模型：{self.model_dir}")
            _prepare_ort()
            import sherpa_onnx  # noqa: PLC0415

            self._recognizer = sherpa_onnx.OfflineRecognizer.from_fire_red_asr_ctc(
                model=str(model),
                tokens=str(self.model_dir / "tokens.txt"),
                num_threads=self.num_threads)
            return self._recognizer

    def transcribe(self, wav_path: str | Path) -> str:
        return self.transcribe_samples(read_wav_16k(wav_path))

    def transcribe_samples(self, samples) -> str:
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return ""
        with self._lock:
            recognizer = self._ensure_recognizer()
            stream = recognizer.create_stream()
            stream.accept_waveform(16000, samples)
            recognizer.decode_stream(stream)
            return clean_transcript(str(getattr(stream.result, "text", "") or ""))

    def synthesize(self, text: str, out_dir: str | Path | None = None,
                   max_chars: int = MAX_TTS_CHARS) -> Path:
        spoken = tts_text(text, max_chars)
        if not spoken:
            raise ValueError("没有可朗读的文本（或超过长度限制）")
        out = Path(out_dir) if out_dir else Path(tempfile.gettempdir()) / "eel-tts"
        out.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha1(
            (self.tts_voice + "\n" + spoken).encode("utf-8")).hexdigest()[:16]
        wav = out / f"tts-{key}.wav"
        if wav.exists() and wav.stat().st_size > 1000:
            return wav
        with self._tts_lock:
            if wav.exists() and wav.stat().st_size > 1000:
                return wav
            txt = out / f"tts-{key}.txt"
            txt.write_text(spoken, encoding="utf-8-sig")
            cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", str(TTS_SCRIPT),
                   "-TextFile", str(txt), "-OutFile", str(wav)]
            if self.tts_voice:
                cmd += ["-Voice", self.tts_voice]
            try:
                proc = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=90,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            finally:
                try:
                    txt.unlink()
                except OSError:
                    pass
            if proc.returncode != 0 or not wav.exists() or wav.stat().st_size < 1000:
                raise RuntimeError(
                    f"TTS 失败：{proc.stderr.strip()[-200:] or proc.stdout.strip()[-200:]}")
            return wav


def _self_test() -> int:  # pragma: no cover - 手动检查用
    import sys

    engine = Speech()
    print("model:", engine.model_dir, "available:", engine.model_available)
    if len(sys.argv) > 1:
        for path in sys.argv[1:]:
            print(path, "→", engine.transcribe(path))
    else:
        wav = engine.synthesize("你好，我是鲸鱼娘。")
        print("tts:", wav, wav.stat().st_size)
        print("asr:", engine.transcribe(wav))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_self_test())
