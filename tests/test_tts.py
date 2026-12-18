import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.voice import Speech  # noqa: E402


class FakeSpeech(Speech):
    def __init__(self, edge_ok=True, sapi_ok=True):
        super().__init__(tts_voice="zh-CN-XiaoxiaoNeural")
        self.edge_ok = edge_ok
        self.sapi_ok = sapi_ok
        self.edge_calls = 0
        self.sapi_calls = 0

    def _synthesize_edge(self, spoken, out):
        self.edge_calls += 1
        if not self.edge_ok:
            raise RuntimeError("edge down")
        target = out / "edge.mp3"
        target.write_bytes(b"x" * 2000)
        return target

    def _synthesize_sapi(self, spoken, out):
        self.sapi_calls += 1
        if not self.sapi_ok:
            raise RuntimeError("sapi down")
        target = out / "sapi.wav"
        target.write_bytes(b"x" * 2000)
        return target


class TestTtsFallback(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_auto_prefers_edge(self):
        speech = FakeSpeech()
        path = speech.synthesize("你好", out_dir=self.tmp)
        self.assertEqual(path.name, "edge.mp3")
        self.assertEqual(speech.edge_calls, 1)
        self.assertEqual(speech.sapi_calls, 0)

    def test_auto_falls_back_to_sapi(self):
        speech = FakeSpeech(edge_ok=False)
        with contextlib.redirect_stdout(io.StringIO()):
            path = speech.synthesize("你好", out_dir=self.tmp)
        self.assertEqual(path.name, "sapi.wav")
        self.assertEqual(speech.edge_calls, 1)
        self.assertEqual(speech.sapi_calls, 1)

    def test_edge_only_raises_without_fallback(self):
        speech = FakeSpeech(edge_ok=False)
        with self.assertRaises(RuntimeError):
            speech.synthesize("你好", out_dir=self.tmp, engine="edge")
        self.assertEqual(speech.sapi_calls, 0)

    def test_sapi_only_skips_edge(self):
        speech = FakeSpeech()
        path = speech.synthesize("你好", out_dir=self.tmp, engine="sapi")
        self.assertEqual(path.name, "sapi.wav")
        self.assertEqual(speech.edge_calls, 0)


if __name__ == "__main__":
    unittest.main()
