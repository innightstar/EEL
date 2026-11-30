import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.amortize import Payback, account  # noqa: E402


class TestBreakEven(unittest.TestCase):
    def test_break_even_is_training_over_savings(self):
        a = account("t", training_area=1000, serve_area_frozen=100,
                    serve_area_before=200)
        self.assertEqual(a.saved_per_inference, 100)
        self.assertAlmostEqual(a.break_even, 10.0)

    def test_not_paid_back_before_break_even(self):
        a = account("t", training_area=1000, serve_area_frozen=100,
                    serve_area_before=200, inferences=9)
        self.assertFalse(a.paid_back)
        a.inferences = 10
        self.assertTrue(a.paid_back)

    def test_no_savings_means_no_break_even(self):
        """省不出成本时，回本点是"不存在"，不是 0 也不是无穷。"""
        a = account("t", training_area=1000, serve_area_frozen=200,
                    serve_area_before=200)
        self.assertIsNone(a.break_even)
        self.assertFalse(a.paid_back)
        self.assertIn("不划算", a.describe())

    def test_frozen_more_expensive_is_also_not_worth_it(self):
        a = account("t", training_area=1000, serve_area_frozen=250,
                    serve_area_before=200)
        self.assertLess(a.saved_per_inference, 0)
        self.assertIsNone(a.break_even)

    def test_net_is_negative_before_payback(self):
        a = account("t", training_area=1000, serve_area_frozen=100,
                    serve_area_before=200, inferences=5)
        self.assertLess(a.net(), 0)
        self.assertGreater(a.net(20), 0)

    def test_zero_training_pays_back_immediately(self):
        a = account("t", training_area=0, serve_area_frozen=100,
                    serve_area_before=200)
        self.assertEqual(a.break_even, 0.0)
        self.assertTrue(a.paid_back)


class TestPayback(unittest.TestCase):
    def test_aggregates_across_classes(self):
        p = Payback(accounts=[
            account("a", training_area=600, serve_area_frozen=100, serve_area_before=200),
            account("b", training_area=400, serve_area_frozen=50, serve_area_before=100),
        ])
        self.assertEqual(p.total_training, 1000)
        self.assertEqual(p.total_saved, 150)
        self.assertIn("合计", p.describe())

    def test_empty_is_reported_not_crashed(self):
        self.assertIn("没有可摊销", Payback().describe())


if __name__ == "__main__":
    unittest.main()
