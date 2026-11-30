import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.amortize import (  # noqa: E402
    DEFAULT_SAFETY,
    TRAIN_BOTH,
    TRAIN_CAPABILITY,
    TRAIN_NONE,
    Payback,
    account,
    decide,
)


def _accounts():
    # 真实量级：能力训练 23322 面积 / 每次省 2284.5 → 回本 10.2 次
    cap = account("cap", training_area=23322, serve_area_frozen=1773,
                  serve_area_before=4057)
    # 压缩训练 82618 面积 / 每次省 1269.5 → 回本 65.1 次
    comp = account("comp", training_area=82618, serve_area_frozen=503.5,
                   serve_area_before=1773)
    return cap, comp


class TestDecide(unittest.TestCase):
    def test_cannot_deliver_forces_capability_training(self):
        cap, comp = _accounts()
        d = decide(quality_now=0.0, expected_inferences=1,
                   capability=cap, compression=comp)
        self.assertEqual(d.train, TRAIN_CAPABILITY)
        self.assertTrue(any("无法交付" in r for r in d.reasons))

    def test_low_volume_skips_compression(self):
        cap, comp = _accounts()
        d = decide(quality_now=1.0, expected_inferences=20,
                   capability=cap, compression=comp)
        self.assertEqual(d.train, TRAIN_NONE)
        self.assertTrue(any("压缩不划算" in r for r in d.reasons))

    def test_high_volume_takes_compression(self):
        cap, comp = _accounts()
        d = decide(quality_now=1.0, expected_inferences=500,
                   capability=cap, compression=comp)
        self.assertEqual(d.train, TRAIN_BOTH)

    def test_safety_margin_matters(self):
        cap, comp = _accounts()
        need = comp.break_even
        # 正好在回本点上：没有安全边际就不该下注
        d = decide(quality_now=1.0, expected_inferences=int(need),
                   capability=cap, compression=comp)
        self.assertEqual(d.train, TRAIN_NONE)
        # 跨过安全边际才做
        d2 = decide(quality_now=1.0, expected_inferences=int(need * DEFAULT_SAFETY) + 1,
                    capability=cap, compression=comp)
        self.assertEqual(d2.train, TRAIN_BOTH)

    def test_unknown_volume_never_compresses(self):
        cap, comp = _accounts()
        d = decide(quality_now=1.0, expected_inferences=None,
                   capability=cap, compression=comp)
        self.assertEqual(d.train, TRAIN_NONE)
        self.assertTrue(any("未知" in r for r in d.reasons))

    def test_no_savings_never_compresses(self):
        flat = account("flat", training_area=1000, serve_area_frozen=200,
                       serve_area_before=200)
        d = decide(quality_now=1.0, expected_inferences=10000, compression=flat)
        self.assertEqual(d.train, TRAIN_NONE)

    def test_capability_note_mentions_break_even(self):
        cap, _ = _accounts()
        d = decide(quality_now=0.0, expected_inferences=1, capability=cap)
        self.assertIn("回本", d.note)

    def test_describe_is_readable(self):
        cap, comp = _accounts()
        text = decide(quality_now=1.0, expected_inferences=500,
                      capability=cap, compression=comp).describe()
        self.assertIn("压缩", text)
        self.assertIn("理由", text)


if __name__ == "__main__":
    unittest.main()
