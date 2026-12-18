"""本地 RVC 变声 worker 的 HTTP 客户端。

worker 由 `scripts/start_rvc.ps1` 启动，跑在独立 venv 里，加载
沃雅妮莎的 RVC ONNX 模型；主 bot 把 Edge TTS 的源音频路径和输出
路径发给它，worker 完成后写 WAV 回来。worker 不可用时调用方退回原声。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path


def _url(base: str, path: str) -> str:
    return base.rstrip("/") + "/" + path.lstrip("/")


def health(base: str, timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request(_url(base, "/health"),
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return bool(data.get("ok"))
    except Exception:
        return False


def convert(base: str, input_path: str | Path, output_path: str | Path,
            *, pitch: int = 0, index_rate: float = 0.6,
            f0_method: str = "rmvpe", protect: float = 0.33,
            timeout: float = 180.0) -> Path:
    """请求 worker 变声；成功返回输出 WAV 路径，失败抛异常。"""
    source = Path(input_path).resolve()
    target = Path(output_path).resolve()
    payload = {
        "input_path": str(source),
        "output_path": str(target),
        "pitch": int(pitch),
        "index_rate": float(index_rate),
        "f0_method": str(f0_method),
        "protect": float(protect),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        _url(base, "/convert"), data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(
            f"RVC worker HTTP {exc.code}: {detail}") from exc
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"RVC worker 返回非 JSON：{raw[:200]}") from exc
    if not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "RVC worker 转换失败"))
    produced = Path(result.get("output_path") or target)
    if not produced.exists() or produced.stat().st_size < 1000:
        raise RuntimeError("RVC worker 未生成有效 WAV")
    return produced
