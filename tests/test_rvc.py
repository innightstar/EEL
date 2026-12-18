import contextlib
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel import rvc  # noqa: E402
from eel.voice import Speech  # noqa: E402


class _StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def _send(self, status, payload):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path != "/health":
            self._send(404, {"ok": False})
            return
        ok = getattr(self.server, "health_ok", True)
        self._send(200 if ok else 503, {"ok": ok})

    def do_POST(self):  # noqa: N802
        if self.path != "/convert":
            self._send(404, {"ok": False})
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.calls.append(body)
        if getattr(self.server, "fail", False):
            self._send(500, {"ok": False, "error": "boom"})
            return
        target = Path(body["output_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"RIFF" + b"x" * 2000)
        self._send(200, {"ok": True, "output_path": str(target)})


class RvcStubServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.httpd.fail = False
        self.httpd.health_ok = True
        self.httpd.calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_health_ok_and_down(self):
        self.assertTrue(rvc.health(self.url, timeout=1.0))
        self.httpd.health_ok = False
        self.assertFalse(rvc.health(self.url, timeout=1.0))

    def test_convert_success(self):
        source = self.tmp / "in.mp3"
        source.write_bytes(b"x" * 2000)
        target = self.tmp / "out.wav"
        result = rvc.convert(self.url, source, target)
        self.assertEqual(result, target.resolve())
        self.assertGreater(target.stat().st_size, 1000)
        self.assertEqual(self.httpd.calls[0]["input_path"], str(source.resolve()))
        self.assertEqual(self.httpd.calls[0]["output_path"], str(target.resolve()))

    def test_speech_defaults_prefer_pm(self):
        speech = Speech()
        self.assertEqual(speech.rvc_f0_method, "pm")
        self.assertEqual(speech.rvc_index_rate, 0.3)
        self.assertEqual(speech.rvc_protect, 0.2)

    def test_convert_http_error_mentions_detail(self):
        source = self.tmp / "in.mp3"
        source.write_bytes(b"x" * 2000)
        self.httpd.fail = True
        with self.assertRaises(RuntimeError) as ctx:
            rvc.convert(self.url, source, self.tmp / "out.wav")
        self.assertIn("500", str(ctx.exception))
        self.assertIn("boom", str(ctx.exception))

    def test_speech_uses_rvc_and_caches(self):
        source = self.tmp / "edge.mp3"
        source.write_bytes(b"x" * 2000)
        speech = Speech()
        speech.rvc_url = self.url
        speech.rvc_available = True
        first = speech._maybe_rvc(source, self.tmp)
        self.assertEqual(first.suffix, ".wav")
        self.assertGreater(first.stat().st_size, 1000)
        second = speech._maybe_rvc(source, self.tmp)
        self.assertEqual(second, first)
        self.assertEqual(len(self.httpd.calls), 1)

    def test_speech_falls_back_to_source_on_error(self):
        source = self.tmp / "edge.mp3"
        source.write_bytes(b"x" * 2000)
        speech = Speech()
        speech.rvc_url = self.url
        speech.rvc_available = True
        self.httpd.fail = True
        with contextlib.redirect_stdout(io.StringIO()):
            result = speech._maybe_rvc(source, self.tmp)
        self.assertEqual(result, source)


if __name__ == "__main__":
    unittest.main()
