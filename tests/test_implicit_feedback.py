import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.behavior import Behaviour  # noqa: E402
from eel.implicit_feedback import (  # noqa: E402
    FeedbackSignal,
    apply,
    extract,
    load,
    record,
    stats,
)


class TestExtract(unittest.TestCase):
    def test_complaint_length(self):
        signals = extract("这是一个很长的回答" * 10, "太长了")
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].kind, "complaint")
        self.assertEqual(signals[0].target, "length")
        self.assertLess(signals[0].valence, 0)

    def test_correction(self):
        signals = extract("Rust 是用 GC 的", "不对，你搞错了")
        self.assertEqual(signals[0].kind, "correction")
        self.assertEqual(signals[0].target, "accuracy")

    def test_tone_complaint(self):
        self.assertEqual(extract("哈哈哈", "别吐槽")[0].target, "tone")

    def test_praise_is_weak(self):
        signals = extract("…", "谢谢")
        self.assertEqual(signals[0].kind, "praise")
        self.assertLessEqual(signals[0].confidence, 0.5)

    def test_plain_question_is_reask_low_confidence(self):
        signals = extract("…", "那这个要到什么时候？")
        self.assertEqual(signals[0].kind, "reask")
        self.assertLessEqual(signals[0].confidence, 0.3)

    def test_long_message_is_not_feedback(self):
        self.assertEqual(extract("…", "太长了" * 60), [])

    def test_no_feedback_returns_empty(self):
        self.assertEqual(extract("…", "帮我看一下这个报错"), [])

    def test_one_signal_per_message(self):
        self.assertLessEqual(len(extract("…", "太长了，而且不对")), 1)


class TestRecordStats(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "feedback.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_record_and_load(self):
        record(FeedbackSignal(kind="complaint", target="length",
                              valence=-0.6, confidence=0.8,
                              evidence="太长了"), self.path, scope="s1")
        rows = load(self.path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["scope"], "s1")

    def test_stats(self):
        for value in (-0.6, 0.6):
            record(FeedbackSignal(kind="x", target="length", valence=value,
                                  confidence=1.0), self.path)
        result = stats(load(self.path))
        self.assertEqual(result["count"], 2)
        self.assertAlmostEqual(result["score"], 0.0)

    def test_missing_file(self):
        self.assertEqual(load(self.tmp / "nope.jsonl"), [])


class TestApply(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.behaviour = Behaviour(path=self.tmp / "behaviour.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_praise_raises_mood(self):
        before = self.behaviour.state.mood
        apply(FeedbackSignal(kind="praise", valence=0.6, confidence=0.8),
              self.behaviour)
        self.assertGreater(self.behaviour.state.mood, before)

    def test_complaint_lowers_mood(self):
        before = self.behaviour.state.mood
        apply(FeedbackSignal(kind="complaint", valence=-0.6,
                             confidence=0.8), self.behaviour)
        self.assertLess(self.behaviour.state.mood, before)

    def test_low_confidence_ignored(self):
        before = self.behaviour.state.mood
        apply(FeedbackSignal(kind="praise", valence=0.6, confidence=0.2),
              self.behaviour)
        self.assertEqual(self.behaviour.state.mood, before)

    def test_none_behaviour_is_safe(self):
        apply(FeedbackSignal(kind="praise", valence=0.6, confidence=0.8),
              None)


if __name__ == "__main__":
    unittest.main()
