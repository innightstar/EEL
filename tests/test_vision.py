import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.vision import VisionConfig, annotate, describe  # noqa: E402


class _FakeVLM:
    """假视觉端点：返回固定描述，记录收到的请求。"""

    def __init__(self, reply: str = "一张纯红色的图，没有文字。", fail: bool = False):
        self.reply = reply
        self.fail = fail
        self.calls: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):                    # noqa: N802
                n = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(n).decode())
                outer.calls.append({"path": self.path, "body": body,
                                    "auth": self.headers.get("authorization")})
                if outer.fail:
                    self.send_response(401)
                    payload = b'{"error":"bad key"}'
                else:
                    payload = json.dumps({"choices": [
                        {"message": {"content": outer.reply}}]}).encode()
                    self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                return

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def config(self) -> VisionConfig:
        return VisionConfig(
            base_url=f"http://127.0.0.1:{self.httpd.server_address[1]}/v1",
            api_key="k", model="vlm-test")

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestVisionConfig(unittest.TestCase):
    def test_not_ready_without_model(self):
        self.assertFalse(VisionConfig(base_url="x", api_key="y").ready)

    def test_ready_with_all_fields(self):
        self.assertTrue(VisionConfig("x", "y", "z").ready)


class TestDescribe(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__file__).resolve().parent.parent / "runs" / "_vision"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.image = self.tmp / "red.png"
        from PIL import Image

        Image.new("RGB", (8, 8), (255, 0, 0)).save(self.image)

    def test_describe_returns_text(self):
        vlm = _FakeVLM()
        try:
            text = describe(self.image, vlm.config)
        finally:
            vlm.close()
        self.assertIn("红", text)

    def test_request_shape(self):
        vlm = _FakeVLM()
        try:
            describe(self.image, vlm.config, question="什么颜色？")
        finally:
            vlm.close()
        call = vlm.calls[-1]
        self.assertTrue(call["path"].endswith("/chat/completions"))
        self.assertEqual(call["auth"], "Bearer k")
        content = call["body"]["messages"][0]["content"]
        self.assertEqual(content[0]["text"], "什么颜色？")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_http_error_raises_with_detail(self):
        vlm = _FakeVLM(fail=True)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                describe(self.image, vlm.config)
        finally:
            vlm.close()
        self.assertIn("401", str(ctx.exception))

    def test_unconfigured_raises(self):
        with self.assertRaises(RuntimeError) as ctx:
            describe(self.image, VisionConfig())
        self.assertIn("未配置", str(ctx.exception))


class TestAnnotate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__file__).resolve().parent.parent / "runs" / "_vision"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.image = self.tmp / "a.png"
        from PIL import Image

        Image.new("RGB", (8, 8), (0, 0, 255)).save(self.image)

    def test_annotate_returns_one_note_per_image(self):
        vlm = _FakeVLM("蓝色方块")
        try:
            notes = annotate([{"type": "image",
                               "data": {"local": str(self.image)}}], vlm.config)
        finally:
            vlm.close()
        self.assertEqual(len(notes), 1)
        self.assertIn("蓝色", notes[0])

    def test_failure_is_reported_not_silent(self):
        vlm = _FakeVLM(fail=True)
        try:
            notes = annotate([{"type": "image",
                               "data": {"local": str(self.image)}}], vlm.config)
        finally:
            vlm.close()
        self.assertIn("无法解析", notes[0])

    def test_no_local_path_skipped(self):
        notes = annotate([{"type": "image", "data": {}}], VisionConfig("x", "y", "z"))
        self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
