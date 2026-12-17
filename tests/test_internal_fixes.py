import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.acpclient import _image_mime  # noqa: E402


class TestImageMime(unittest.TestCase):
    def test_png(self):
        self.assertEqual(_image_mime(b"\x89PNG\r\n\x1a\nrest"), "image/png")

    def test_jpeg(self):
        self.assertEqual(_image_mime(b"\xff\xd8\xff\xe0rest"), "image/jpeg")

    def test_gif(self):
        self.assertEqual(_image_mime(b"GIF89a..."), "image/gif")

    def test_webp(self):
        self.assertEqual(_image_mime(b"RIFF\0\0\0\0WEBPVP8 "), "image/webp")

    def test_bmp(self):
        self.assertEqual(_image_mime(b"BMrest"), "image/bmp")

    def test_unknown(self):
        self.assertEqual(_image_mime(b"<html>not an image</html>"), "")

    def test_empty(self):
        self.assertEqual(_image_mime(b""), "")


class TestExploreSkips(unittest.TestCase):
    def test_skips_superseded_low_confidence_memory(self):
        from eel.explore import pick_topics

        topics = pick_topics([], [
            {"key": "fact/x", "value": "v", "confidence": 0.2,
             "superseded_by": "newer", "source": "explore"},
        ])
        self.assertEqual(topics, [])

    def test_skips_explore_sourced_low_confidence(self):
        from eel.explore import pick_topics

        topics = pick_topics([], [
            {"key": "fact/x", "value": "v", "confidence": 0.2,
             "superseded_by": "", "source": "explore"},
        ])
        self.assertEqual(topics, [])

    def test_keeps_conversation_low_confidence(self):
        from eel.explore import pick_topics

        topics = pick_topics([], [
            {"key": "k", "value": "v", "confidence": 0.2,
             "superseded_by": "", "source": "extract"},
        ])
        self.assertEqual(len(topics), 1)


class TestRecordGapFilter(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "gaps.jsonl"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_conversational_unknown_not_recorded(self):
        from eel.explore import record_gap

        self.assertFalse(record_gap("不知道他怎么了", "小林你怎么了", self.path))
        self.assertFalse(record_gap("我这边没收到小林的消息", "小林你怎么了",
                                    self.path))

    def test_knowledge_gap_recorded(self):
        from eel.explore import record_gap

        self.assertTrue(record_gap("这个我不知道", "sqlite-vec 是什么", self.path))


if __name__ == "__main__":
    unittest.main()
