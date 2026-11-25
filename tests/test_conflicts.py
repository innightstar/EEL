import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.conflicts import (  # noqa: E402
    check,
    competing_predictions,
    parse_derived_from,
    review_queue,
    stale_knowledge,
)
from eel.distill import distill_one  # noqa: E402
from eel.model import Asset, AssetSet  # noqa: E402

NODES = ROOT / "assets" / "nodes"


class TestParseDerivedFrom(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(parse_derived_from("flow.install@v3"), ("flow.install", 3))

    def test_bad(self):
        self.assertIsNone(parse_derived_from(None))
        self.assertIsNone(parse_derived_from("flow.install"))
        self.assertIsNone(parse_derived_from("flow.install@x"))


class TestStale(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_fresh_record_has_no_findings(self):
        d = distill_one(self.assets["flow.install"], {"dep-repair"}, commit="c")
        self.assertEqual(stale_knowledge([d.knowledge], self.assets), [])

    def test_source_missing(self):
        k = Asset.from_dict({
            "id": "knowledge.gone", "kind": "knowledge", "action": None,
            "expects": {}, "origin": {"derived_from": "flow.gone@v1"},
        })
        findings = stale_knowledge([k], self.assets)
        self.assertEqual(findings[0].reason, "source_missing")

    def test_missing_origin_is_stale(self):
        k = Asset.from_dict({"id": "knowledge.x", "kind": "knowledge", "action": None})
        self.assertEqual(stale_knowledge([k], self.assets)[0].reason, "source_missing")

    def test_version_drift(self):
        asset = self.assets["flow.install"]
        d = distill_one(asset, {"dep-repair"}, commit="c")
        asset.version += 1
        findings = stale_knowledge([d.knowledge], self.assets)
        self.assertEqual(findings[0].reason, "version_drift")

    def test_expectation_drift(self):
        """资产改了承诺而知识没跟上——最危险的一种，因为看起来完全有效。"""
        asset = self.assets["flow.install"]
        d = distill_one(asset, {"dep-repair"}, commit="c")
        asset.expects = {"build": "ok"}  # 承诺变了
        findings = stale_knowledge([d.knowledge], self.assets)
        self.assertIn("expectation_drift", [f.reason for f in findings])

    def test_source_not_found_by_commit(self):
        # 知识记录里 commit 只是溯源信息，不参与过期判定（否则每次提交都报过期）
        entry = distill_one(self.assets["flow.install"], {"dep-repair"}, commit="old")
        self.assertEqual(stale_knowledge([entry.knowledge], self.assets), [])


def _knowledge(kid: str, derived_from: str, entry_cond: str, expects: dict) -> Asset:
    return Asset.from_dict({
        "id": kid,
        "kind": "knowledge",
        "action": None,
        "entry": {"all_of": [entry_cond]},
        "expects": expects,
        "origin": {"derived_from": derived_from},
    })


class TestCompeting(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_alternatives_on_same_handle_are_flagged(self):
        # 同一适用条件、同一句柄、不同预测，且都不读该句柄 → 互斥主张
        a = _knowledge("knowledge.a", "flow.install@v3", "build == broken", {"build": "fixed"})
        b = _knowledge("knowledge.b", "flow.clear-cache@v1", "build == broken", {"build": "ok"})
        findings = competing_predictions([a, b], self.assets)
        self.assertTrue(findings)
        self.assertEqual(findings[0].handle, "build")

    def test_sequential_steps_are_not_competing(self):
        # rebuild 读 build，所以它是 install 的下游，不是互斥主张
        a = distill_one(self.assets["flow.install"], {"dep-repair"}, commit="c").knowledge
        b = distill_one(self.assets["flow.rebuild"], {"dep-repair"}, commit="c").knowledge
        self.assertEqual(competing_predictions([a, b], self.assets), [])

    def test_same_prediction_is_not_conflict(self):
        # install 与 clear-cache 都预测 build=fixed：一致，不是冲突
        a = distill_one(self.assets["flow.install"], {"dep-repair"}, commit="c").knowledge
        b = distill_one(self.assets["flow.clear-cache"], {"cache-repair"}, commit="c").knowledge
        self.assertEqual(competing_predictions([a, b], self.assets), [])

    def test_different_entry_conditions_are_not_competing(self):
        a = _knowledge("knowledge.a", "flow.install@v3", "cause == missing_dep", {"build": "fixed"})
        b = _knowledge("knowledge.b", "flow.clear-cache@v1", "cause == stale_cache", {"build": "ok"})
        self.assertEqual(competing_predictions([a, b], self.assets), [])


class TestCheckAndQueue(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_stale_does_not_enter_review_queue(self):
        """过期可自动处理，人的注意力只花在机器不能裁决的事上。"""
        k = Asset.from_dict({
            "id": "knowledge.gone", "kind": "knowledge", "action": None,
            "expects": {}, "origin": {"derived_from": "flow.gone@v1"},
        })
        report = check([k], self.assets)
        self.assertTrue(report.stale)
        self.assertEqual(review_queue(report), [])

    def test_competing_enters_review_queue(self):
        a = _knowledge("knowledge.a", "flow.install@v3", "build == broken", {"build": "fixed"})
        b = _knowledge("knowledge.b", "flow.clear-cache@v1", "build == broken", {"build": "ok"})
        report = check([a, b], self.assets)
        self.assertTrue(report.competing)
        self.assertTrue(review_queue(report))


if __name__ == "__main__":
    unittest.main()
