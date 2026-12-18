"""本地 RVC 变声 worker。

在 `D:\\EEL-RVC\\venv` 里运行，加载沃雅妮莎的 RVC ONNX 模型，
通过 loopback HTTP 给主 bot 提供 /health 和 /convert。

主 bot 永远不直接 import torch / RVC；它只把源音频路径和目标路径发过来。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = r"D:\EEL-RVC\woyanisha08\woyanisha08_fixed.onnx"
DEFAULT_INDEX = (r"D:\EEL-RVC\woyanisha08"
                 r"\woyanisha08_added_IVF156_Flat_nprobe_1_woyanisha08_v2.index")
DEFAULT_VEC = r"D:\EEL-RVC\models\vec-768-layer-12.onnx"
DEFAULT_MODELS_DIR = r"D:\EEL-RVC\models"


class State:
    def __init__(self, converter, args) -> None:
        self.converter = converter
        self.args = args
        self.lock = threading.RLock()
        self.started = time.time()
        self.conversions = 0
        self.errors = 0
        self.allowed = [Path(p).resolve() for p in args.allow_root]


def allowed_path(state: State, value: str) -> Path:
    path = Path(value).expanduser().resolve()
    if not any(path == root or root in path.parents for root in state.allowed):
        raise ValueError(f"path outside allowed roots: {path}")
    return path


class Handler(BaseHTTPRequestHandler):
    server_version = "EelRVC/1.0"

    @property
    def state(self) -> State:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # noqa: N802
        logging.info("http %s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/") != "/health":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        s = self.state
        self._send_json(200, {
            "ok": True,
            "model": s.args.model,
            "index": s.args.index,
            "device": s.args.device,
            "sampling_rate": s.args.sampling_rate,
            "hop_size": s.args.hop_size,
            "f0_method": s.args.f0_method,
            "index_rate": s.args.index_rate,
            "started_at": s.started,
            "conversions": s.conversions,
            "errors": s.errors,
        })

    def do_POST(self):  # noqa: N802
        if self.path.rstrip("/") != "/convert":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        s = self.state
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 64 * 1024:
                raise ValueError("invalid body length")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            input_path = allowed_path(s, str(body["input_path"]))
            output_path = allowed_path(s, str(body["output_path"]))
            if not input_path.is_file():
                raise FileNotFoundError(str(input_path))
            output_path.parent.mkdir(parents=True, exist_ok=True)
            pitch = int(body.get("pitch", 0))
            index_rate = float(body.get("index_rate", s.args.index_rate))
            f0_method = str(body.get("f0_method", s.args.f0_method))
            protect = float(body.get("protect", s.args.protect))
            started = time.time()
            with s.lock:
                s.converter.convert(
                    input_path=str(input_path),
                    output_path=str(output_path),
                    pitch=pitch,
                    index_path=s.args.index,
                    index_rate=index_rate,
                    f0_method=f0_method,
                    protect=protect,
                )
                s.conversions += 1
            elapsed = time.time() - started
            logging.info("converted %s -> %s in %.2fs (in %.2fs)",
                         input_path.name, output_path.name, elapsed,
                         output_path.stat().st_size / 1024 / 1024)
            self._send_json(200, {
                "ok": True,
                "output_path": str(output_path),
                "elapsed_s": round(elapsed, 3),
            })
        except Exception as exc:
            s.errors += 1
            logging.error("convert failed: %s", exc)
            logging.error(traceback.format_exc())
            self._send_json(500, {"ok": False,
                                  "error": f"{type(exc).__name__}: {exc}"})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5057)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--index", default=DEFAULT_INDEX)
    ap.add_argument("--vec", default=DEFAULT_VEC)
    ap.add_argument("--models-dir", default=DEFAULT_MODELS_DIR)
    ap.add_argument("--sampling-rate", type=int, default=40000)
    ap.add_argument("--hop-size", type=int, default=512)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--index-rate", type=float, default=0.6)
    ap.add_argument("--f0-method", default="rmvpe")
    ap.add_argument("--protect", type=float, default=0.33)
    ap.add_argument("--log-file", default=str(ROOT / "runs" / "rvc" / "worker.log"))
    ap.add_argument("--allow-root", action="append", default=None)
    args = ap.parse_args()
    args.allow_root = args.allow_root or [str(ROOT), r"D:\EEL-RVC",
                                          r"C:\Users\26512\AppData\Local\Temp"]
    Path(args.log_file).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(args.log_file, encoding="utf-8"),
                  logging.StreamHandler(sys.stdout)],
    )
    logging.info("starting RVC worker model=%s device=%s", args.model, args.device)
    from tts_with_rvc import OnnxRVCConverter

    converter = OnnxRVCConverter(
        model_path=args.model,
        device=args.device,
        sampling_rate=args.sampling_rate,
        hop_size=args.hop_size,
        vec_path=args.vec,
        models_dir=args.models_dir,
        random_seed=1234,
    )
    state = State(converter, args)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    server.state = state  # type: ignore[attr-defined]
    logging.info("RVC worker ready on http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        converter.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
