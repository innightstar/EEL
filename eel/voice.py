"""语音：入站转写 + 出站合成。

- 入站：NapCat 的 `get_record` 把 QQ 语音（silk）转成 wav，
  本机 sherpa-onnx 的 FireRed ASR2 CTC int8 模型转写为文字。
- 出站：默认 edge-tts 神经中文语音（zh-CN-XiaoxiaoNeural）合成 mp3；
  离线/失败回退 Windows SAPI（Microsoft Huihui）wav。
  经 NapCat 的 record 消息段发送（NapCat 负责转 silk）；
  本地播放 wav 用 winsound、mp3 用 Windows MCI。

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

try:
    import winsound  # type: ignore
except Exception:  # pragma: no cover
    winsound = None

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = (ROOT / "models" /
             "sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25")
TTS_SCRIPT = ROOT / "scripts" / "sapi_tts.ps1"
DEFAULT_TTS_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_SAPI_VOICE = "Microsoft Huihui Desktop"
MAX_TTS_CHARS = 160
EDGE_TIMEOUT_S = 15.0
RVC_TIMEOUT_S = 180.0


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
VOICE_MARKER = re.compile(r"\[\[\s*向?语音\s*\]\]")


def take_voice_marker(text: str) -> tuple[str, bool]:
    """取 Agent 的主动语音标记 [[语音]]（兼容旧的 [[向语音]]）。

    返回 (干净正文, 是否请求了语音)。标记本身不会发给用户。
    """
    raw = str(text or "")
    wanted = bool(VOICE_MARKER.search(raw))
    return VOICE_MARKER.sub("", raw).strip(), wanted


def tts_text(text: str, max_chars: int = MAX_TTS_CHARS) -> str:
    """把回复变成适合朗读的短文本；太长/太空则返回空串（调用方回退文本）。"""
    text = str(text or "")
    text = re.sub(r"```.*?```", "（代码略）", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"https?://\S+", "链接", text)
    text = VOICE_MARKER.sub("", text)
    text = re.sub(r"\[\[\s*不回\s*\]\]", "", text)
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


def play_audio(path: str | Path) -> None:
    """本地播放 wav（winsound）或 mp3（MCI）；阻塞到播完。"""
    path = Path(path)
    if path.suffix.lower() == ".wav" and winsound is not None:
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        return
    if os.name != "nt":
        raise RuntimeError("本地播放目前只支持 Windows")
    import ctypes
    import uuid

    mci = ctypes.windll.winmm.mciSendStringW
    buf = ctypes.create_unicode_buffer(512)
    alias = "eeltts" + uuid.uuid4().hex[:8]
    device = "waveaudio" if path.suffix.lower() == ".wav" else "mpegvideo"

    def send(cmd: str) -> None:
        rc = mci(cmd, buf, 511, 0)
        if rc != 0:
            err = ctypes.create_unicode_buffer(512)
            ctypes.windll.winmm.mciGetErrorStringW(rc, err, 511)
            raise RuntimeError(f"MCI 播放失败：{err.value or rc}")

    try:
        send(f'open "{path}" type {device} alias {alias}')
        send(f"play {alias} wait")
    finally:
        mci(f"close {alias}", buf, 511, 0)


class Speech:
    """ASR（sherpa-onnx）+ TTS（edge-tts 神经语音，回退 SAPI）。"""

    def __init__(self, model_dir: str | Path | None = None,
                 tts_voice: str = DEFAULT_TTS_VOICE,
                 sapi_voice: str = DEFAULT_SAPI_VOICE,
                 tts_engine: str = "auto",
                 num_threads: int = 4,
                 rvc_url: str | None = None,
                 rvc_pitch: int = 0,
                 rvc_index_rate: float = 0.3,
                 rvc_f0_method: str = "pm",
                 rvc_protect: float = 0.2,
                 rvc_model_id: str = "woyanisha08-v2") -> None:
        self.model_dir = Path(model_dir or os.environ.get("EEL_VOICE_MODEL")
                              or MODEL_DIR)
        self.tts_voice = tts_voice or DEFAULT_TTS_VOICE
        self.sapi_voice = sapi_voice or DEFAULT_SAPI_VOICE
        self.tts_engine = (tts_engine or "auto").lower()
        self.num_threads = num_threads
        self.rvc_url = (rvc_url if rvc_url is not None
                        else os.environ.get("EEL_RVC_URL", "")).strip().rstrip("/")
        self.rvc_pitch = int(rvc_pitch or 0)
        self.rvc_index_rate = float(rvc_index_rate)
        self.rvc_f0_method = str(rvc_f0_method or "pm")
        self.rvc_protect = float(rvc_protect)
        self.rvc_model_id = str(rvc_model_id or "woyanisha08-v2")
        self.rvc_available = False
        if self.rvc_url:
            try:
                from .rvc import health
                self.rvc_available = bool(health(self.rvc_url, timeout=2.0))
            except Exception as exc:
                print(f"[TTS] RVC 探测失败：{type(exc).__name__}: {exc}",
                      flush=True)
            print(f"[TTS] RVC 声线："
                  f"{'开' if self.rvc_available else '不可用（使用原声）'}"
                  f"（{self.rvc_url}；f0={self.rvc_f0_method}，"
                  f"index={self.rvc_index_rate:g}，"
                  f"protect={self.rvc_protect:g}）", flush=True)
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
                   max_chars: int = MAX_TTS_CHARS,
                   engine: str | None = None) -> Path:
        spoken = tts_text(text, max_chars)
        if not spoken:
            raise ValueError("没有可朗读的文本（或超过长度限制）")
        out = Path(out_dir) if out_dir else Path(tempfile.gettempdir()) / "eel-tts"
        out.mkdir(parents=True, exist_ok=True)
        mode = (engine or self.tts_engine or "auto").lower()
        if mode not in ("auto", "edge", "sapi"):
            mode = "auto"
        source: Path | None = None
        if mode in ("auto", "edge"):
            try:
                source = self._synthesize_edge(spoken, out)
            except Exception as exc:
                if mode == "edge":
                    raise
                print(f"[TTS] edge 合成失败，回退 SAPI："
                      f"{type(exc).__name__}: {exc}", flush=True)
        if source is None:
            source = self._synthesize_sapi(spoken, out)
        return self._maybe_rvc(source, out)

    def _maybe_rvc(self, source: Path, out: Path) -> Path:
        if not (self.rvc_url and self.rvc_available):
            return source
        key = hashlib.sha1(
            f"rvc\n{self.rvc_model_id}\n{self.rvc_pitch}\n"
            f"{self.rvc_index_rate}\n{self.rvc_protect}\n"
            f"{self.rvc_f0_method}\n{source.name}".encode("utf-8")
        ).hexdigest()[:16]
        target = out / f"rvc-{key}.wav"
        if target.exists() and target.stat().st_size > 1000:
            return target
        try:
            from .rvc import convert
            convert(self.rvc_url, source, target,
                    pitch=self.rvc_pitch,
                    index_rate=self.rvc_index_rate,
                    f0_method=self.rvc_f0_method,
                    protect=self.rvc_protect,
                    timeout=RVC_TIMEOUT_S)
            if target.exists() and target.stat().st_size > 1000:
                return target
            raise RuntimeError("RVC 没有生成音频")
        except Exception as exc:
            print(f"[TTS] RVC 转换失败，回退原声："
                  f"{type(exc).__name__}: {exc}", flush=True)
            return source

    def _synthesize_edge(self, spoken: str, out: Path) -> Path:
        try:
            import asyncio

            import edge_tts
        except Exception as exc:
            raise RuntimeError(f"edge-tts 不可用：{exc}") from exc
        key = hashlib.sha1(
            f"edge\n{self.tts_voice}\n{spoken}".encode("utf-8")).hexdigest()[:16]
        target = out / f"tts-{key}.mp3"
        if target.exists() and target.stat().st_size > 1000:
            return target
        tmp = out / f"tts-{key}.part.mp3"

        async def _run() -> None:
            comm = edge_tts.Communicate(spoken, self.tts_voice)
            await asyncio.wait_for(comm.save(str(tmp)), timeout=EDGE_TIMEOUT_S)

        with self._tts_lock:
            if target.exists() and target.stat().st_size > 1000:
                return target
            try:
                asyncio.run(_run())
                if not tmp.exists() or tmp.stat().st_size < 1000:
                    raise RuntimeError("edge-tts 没有生成音频")
                os.replace(tmp, target)
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return target

    def _synthesize_sapi(self, spoken: str, out: Path) -> Path:
        key = hashlib.sha1(
            f"sapi\n{self.sapi_voice}\n{spoken}".encode("utf-8")).hexdigest()[:16]
        wav = out / f"tts-sapi-{key}.wav"
        if wav.exists() and wav.stat().st_size > 1000:
            return wav
        with self._tts_lock:
            if wav.exists() and wav.stat().st_size > 1000:
                return wav
            txt = out / f"tts-sapi-{key}.txt"
            txt.write_text(spoken, encoding="utf-8-sig")
            cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", str(TTS_SCRIPT),
                   "-TextFile", str(txt), "-OutFile", str(wav)]
            if self.sapi_voice:
                cmd += ["-Voice", self.sapi_voice]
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
                    f"SAPI 失败：{proc.stderr.strip()[-200:] or proc.stdout.strip()[-200:]}")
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
        sapi = engine.synthesize("你好，我是鲸鱼娘。", engine="sapi")
        print("tts(sapi):", sapi, sapi.stat().st_size)
        print("asr(sapi wav):", engine.transcribe(sapi))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_self_test())
