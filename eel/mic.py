"""本地麦克风语音对话：采集 → 能量 VAD → ASR → respond() → TTS 外放。

只负责“听”和“说”；Agent 调用由外部 respond() 回调提供（复用 bot 的
session_factory）。采集用 PyAudio（MME，Insta360 支持 16k 单声道），
外放用 winsound（系统默认输出设备）。

回声/半双工：处理一轮（ASR + Agent + TTS 播放）期间以及播放结束后
一小段时间，采集循环继续读流但丢弃数据，避免扬声器的声音被再识别。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np

try:
    import pyaudio  # type: ignore
except Exception:  # pragma: no cover
    pyaudio = None

from .qqtext import is_no_reply  # noqa: E402
from .voice import play_audio, tts_text  # noqa: E402

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
FRAME_SECONDS = FRAME_MS / 1000.0


class MicListener(threading.Thread):
    def __init__(self, speech, respond, device_hint: str = "Insta360",
                 wake: str = "", tts_max_chars: int = 400,
                 out_dir: str | Path | None = None,
                 silence_ms: int = 800, min_speech_ms: int = 300,
                 max_speech_s: float = 20.0,
                 min_threshold: float = 0.008,
                 cooldown_s: float = 1.0,
                 log=print,
                 admit: Callable[[str], bool] | None = None) -> None:
        super().__init__(name="eel-mic", daemon=True)
        self.speech = speech
        self.respond = respond
        self.device_hint = device_hint
        self.wake = wake or ""
        self.tts_max_chars = tts_max_chars
        self.out_dir = Path(out_dir) if out_dir else None
        self.silence_s = silence_ms / 1000.0
        self.min_speech_s = min_speech_ms / 1000.0
        self.max_speech_s = max_speech_s
        self.min_threshold = min_threshold
        self.cooldown_s = cooldown_s
        self.log = log
        self.admit = admit
        self._stop_event = threading.Event()
        self._mute_until = 0.0
        self._busy = False

    # ---- 生命周期 ----
    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        if pyaudio is None:
            self.log("[麦克风] PyAudio 未安装，无法听现场")
            return
        while not self._stop_event.is_set():
            try:
                self._session()
            except Exception as exc:
                if not self._stop_event.is_set():
                    self.log(f"[麦克风] {type(exc).__name__}: {exc}")
                    self._stop_event.wait(5)
        self.log("[麦克风] 已停止")

    # ---- 内部 ----
    def _find_input(self, pa):
        target = (self.device_hint or "").lower()
        candidates = []
        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if int(info.get("maxInputChannels") or 0) < 1:
                continue
            name = str(info.get("name") or "")
            if target and target.lower() not in name.lower():
                continue
            try:
                supported = pa.is_format_supported(
                    SAMPLE_RATE, input_device=i, input_channels=1,
                    input_format=pyaudio.paInt16)
            except Exception:
                supported = False
            if not supported:
                continue
            host = pa.get_host_api_info_by_index(
                int(info.get("hostApi") or 0)).get("name", "")
            score = 3 if "MME" in host else (2 if "DirectSound" in host else 1)
            candidates.append((score, i, name, host))
        if not candidates:
            raise RuntimeError(
                f"找不到支持 16k 单声道的输入设备：{self.device_hint!r}")
        candidates.sort(reverse=True)
        _score, index, name, host = candidates[0]
        return index, name, host

    def _session(self) -> None:
        pa = pyaudio.PyAudio()
        stream = None
        try:
            index, name, host = self._find_input(pa)
            try:
                output = pa.get_default_output_device_info().get("name")
            except Exception:
                output = "（未知）"
            self.log(f"[麦克风] 输入：{name}（{host}）；输出：{output}")
            stream = pa.open(format=pyaudio.paInt16, channels=1,
                             rate=SAMPLE_RATE, input=True,
                             input_device_index=index,
                             frames_per_buffer=FRAME_SAMPLES)
            self._capture(stream)
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            try:
                pa.terminate()
            except Exception:
                pass

    def _capture(self, stream) -> None:
        # 先听 1 秒，取 20 分位作为环境噪声底噪（有风扇/机箱声时不至于一直触发）。
        calibration: list[float] = []
        for _ in range(int(1.0 / FRAME_SECONDS)):
            data = stream.read(FRAME_SAMPLES, exception_on_overflow=False)
            x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            if x.size:
                calibration.append(float(np.sqrt(np.mean(x * x))))
            if self._stop_event.is_set():
                return
        noise = 0.004
        if calibration:
            noise = min(0.02, max(0.002, float(np.percentile(calibration, 20))))
        self.log(f"[麦克风] 环境噪声：{noise:.4f}"
                 f"（触发阈值 {max(self.min_threshold, noise * 3.0):.4f}）")
        speech_run = 0
        in_speech = False
        frames: list[np.ndarray] = []
        pre = deque(maxlen=8)
        utterance_start = 0.0
        silence_frames = 0
        while not self._stop_event.is_set():
            data = stream.read(FRAME_SAMPLES, exception_on_overflow=False)
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
            now = time.monotonic()
            if self._busy or now < self._mute_until:
                speech_run = 0
                in_speech = False
                frames = []
                pre.clear()
                silence_frames = 0
                continue
            threshold = max(self.min_threshold, noise * 3.0)
            if not in_speech:
                if rms < threshold:
                    noise = 0.995 * noise + 0.005 * rms
                pre.append(samples)
                if rms > threshold:
                    speech_run += 1
                    if speech_run >= 2:
                        in_speech = True
                        frames = list(pre)
                        pre.clear()
                        silence_frames = 0
                        utterance_start = now
                else:
                    speech_run = 0
            else:
                frames.append(samples)
                if rms < threshold * 0.7:
                    silence_frames += 1
                else:
                    silence_frames = 0
                duration = now - utterance_start
                if (silence_frames * FRAME_SECONDS >= self.silence_s
                        or duration >= self.max_speech_s):
                    utterance = (np.concatenate(frames)
                                 if frames else np.zeros(0, dtype=np.float32))
                    in_speech = False
                    speech_run = 0
                    frames = []
                    pre.clear()
                    silence_frames = 0
                    if (len(utterance) / SAMPLE_RATE) >= self.min_speech_s:
                        self._busy = True
                        threading.Thread(
                            target=self._process, args=(utterance,),
                            daemon=True, name="eel-mic-utterance").start()

    def _process(self, samples: np.ndarray) -> None:
        try:
            text = str(self.speech.transcribe_samples(samples) or "").strip()
            if not text:
                self.log("[麦克风] 没听清（转写为空）")
                return
            self.log(f"[麦克风] 听到：{text}")
            if self.wake and self.wake not in text:
                self.log(f"[麦克风] 未含唤醒词 {self.wake!r}，忽略")
                return
            if self.admit is not None:
                try:
                    allowed = bool(self.admit(text))
                except Exception as exc:
                    self.log(f"[麦克风] 门禁异常：{type(exc).__name__}: {exc}")
                    allowed = False
                if not allowed:
                    self.log("[麦克风] 门禁：不回")
                    return
            try:
                raw = self.respond(text)
            except Exception as exc:
                self.log(f"[麦克风] Agent 异常：{type(exc).__name__}: {exc}")
                return
            song = getattr(raw, "song", None)
            reply = getattr(raw, "text", raw)
            reply = str(reply or "").strip()
            if (not reply or is_no_reply(reply)) and not song:
                self.log("[麦克风] 不回复")
                return
            if reply and not is_no_reply(reply):
                spoken = tts_text(reply, self.tts_max_chars)
                if spoken:
                    wav = self.speech.synthesize(
                        spoken, out_dir=self.out_dir,
                        max_chars=self.tts_max_chars)
                    self.log(f"[麦克风] 回复：{reply[:160]}")
                    try:
                        play_audio(wav)
                    except Exception as exc:
                        self.log(f"[麦克风] 播放失败，回退 SAPI："
                                 f"{type(exc).__name__}: {exc}")
                        wav = self.speech.synthesize(
                            spoken, out_dir=self.out_dir,
                            max_chars=self.tts_max_chars, engine="sapi")
                        play_audio(wav)
                else:
                    self.log(f"[麦克风] 回复过长/不可朗读，跳过语音"
                             f"（{len(reply)} 字）：{reply[:80]}")
            if song:
                self.log(f"[麦克风] 唱歌：{Path(song).name}")
                try:
                    play_audio(song)
                except Exception as exc:
                    self.log(f"[麦克风] 唱歌播放失败："
                             f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            self.log(f"[麦克风] 处理失败：{type(exc).__name__}: {exc}")
        finally:
            self._mute_until = time.monotonic() + self.cooldown_s
            self._busy = False
