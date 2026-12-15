import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.reward import (  # noqa: E402
    PRIOR,
    RewardModel,
    features,
    samples_from_feedback,
)


class TestFeatures(unittest.TestCase):
    def test_short_reply_not_long(self):
        feats = features("你好", "嗯，在。")
        self.assertEqual(feats["short"], 1.0)
        self.assertEqual(feats["long"], 0.0)

    def test_long_reply_flagged(self):
        feats = features("讲讲", "啊" * 300)
        self.assertEqual(feats["long"], 1.0)

    def test_long_when_not_asked(self):
        feats = features("你好", "啊" * 300)
        self.assertEqual(feats["long_when_not_asked"], 1.0)

    def test_long_when_detail_asked_is_not_penalized(self):
        feats = features("详细讲讲原理", "啊" * 300)
        self.assertEqual(feats["long"], 1.0)
        self.assertEqual(feats["long_when_not_asked"], 0.0)

    def test_meta_leak(self):
        feats = features("q", "我问了海马体，记忆层给我的")
        self.assertEqual(feats["meta_leak"], 1.0)

    def test_flavor(self):
        feats = features("你好", "哼，白饭呢？")
        self.assertEqual(feats["flavor"], 1.0)

    def test_structure_penalized_when_not_asked(self):
        feats = features("你好", "1. a\n2. b\n3. c")
        self.assertGreater(feats["structure_heavy"], 0)


class TestScore(unittest.TestCase):
    def test_prior_meta_leak_lowers_score(self):
        model = RewardModel()
        clean = model.predict("介绍一下", "我是那条鲸，住在 DSH 里。")
        leaky = model.predict("介绍一下", "记忆层让我说我是那条鲸。")
        self.assertLess(leaky, clean)

    def test_short_style_beats_long_unsolicited(self):
        model = RewardModel()
        short = model.predict("你好", "哼，在呢。")
        long_unsolicited = model.predict("你好", "啊" * 400)
        self.assertGreater(short, long_unsolicited)

    def test_range(self):
        model = RewardModel()
        value = model.predict("q", "a")
        self.assertGreaterEqual(value, 0.0)
        self.assertLessEqual(value, 1.0)

    def test_explain_returns_contributions(self):
        model = RewardModel()
        rows = model.explain("q", "我问了海马体，记忆层给了我答案")
        names = {name for name, _, _ in rows}
        self.assertIn("meta_leak", names)


class TestFit(unittest.TestCase):
    def test_no_samples_no_change(self):
        model = RewardModel()
        before = dict(model.weights)
        result = model.fit([])
        self.assertEqual(result["used"], 0)
        self.assertEqual(model.weights, before)

    def test_fit_learns_meta_bad(self):
        model = RewardModel()
        samples = [
            {"ask": "q", "reply": "我问了海马体，记忆层给的",
             "valence": -0.7, "confidence": 0.9},
            {"ask": "q", "reply": "好的，就这么办",
             "valence": 0.6, "confidence": 0.9},
        ] * 20
        model.fit(samples, epochs=300)
        self.assertLess(model.predict("q", "记忆层说的"), 
                        model.predict("q", "就这么办"))

    def test_fit_leaves_prior_regularized(self):
        model = RewardModel()
        samples = [{"ask": "q", "reply": "x", "valence": 0.5,
                    "confidence": 0.8}] * 10
        model.fit(samples, epochs=50)
        for name in PRIOR:
            self.assertLess(abs(model.weights[name] - PRIOR[name]), 3.0)


class TestSamples(unittest.TestCase):
    def test_from_feedback(self):
        rows = [{"prev_ask": "q", "prev_reply": "r", "valence": -0.6,
                 "confidence": 0.8},
                {"prev_reply": "", "valence": 0.5}]
        samples = samples_from_feedback(rows)
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]["valence"], -0.6)

    def test_missing_ask_defaults_empty(self):
        samples = samples_from_feedback([{"prev_reply": "r",
                                          "valence": 0.5}])
        self.assertEqual(samples[0]["ask"], "")


class TestPersist(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_load_roundtrip(self):
        model = RewardModel()
        model.weights["short"] = 0.99
        model.trained = 7
        path = self.tmp / "model.json"
        model.save(path)
        loaded = RewardModel.load(path)
        self.assertAlmostEqual(loaded.weights["short"], 0.99)
        self.assertEqual(loaded.trained, 7)

    def test_load_missing_returns_prior(self):
        self.assertEqual(RewardModel.load(self.tmp / "nope.json").weights,
                         PRIOR)

    def test_load_corrupt_returns_prior(self):
        path = self.tmp / "bad.json"
        path.write_text("{坏", encoding="utf-8")
        self.assertEqual(RewardModel.load(path).weights, PRIOR)


if __name__ == "__main__":
    unittest.main()
