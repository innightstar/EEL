import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.distill import candidates, distill, distill_one, fingerprint  # noqa: E402
from eel.model import Asset, AssetKind, AssetSet, Durability  # noqa: E402
from eel.reuse import ReuseRecord  # noqa: E402
from eel.store import AssetStore  # noqa: E402
from eel.trace import TraceRecord  # noqa: E402

NODES = ROOT / "assets" / "nodes"


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"k-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


class TestDistillOne(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_knowledge_has_no_executable_binding(self):
        src = self.assets["flow.rebuild"]
        d = distill_one(src, {"dep-repair", "cache-repair"}, commit="abc123")
        k = d.knowledge
        self.assertEqual(k.kind, AssetKind.KNOWLEDGE)
        self.assertIsNone(k.action)
        self.assertEqual(k.children, [])
        self.assertFalse(k.is_internal())

    def test_structured_fields_are_preserved_not_rewritten(self):
        """导出而非改写：适用条件和可校验预测必须原样带过来。"""
        src = self.assets["route.repair-missing-dep"]
        d = distill_one(src, {"dep-repair"}, commit="abc123")
        self.assertEqual(d.knowledge.entry.to_dict(), src.entry.to_dict())
        self.assertEqual(d.knowledge.expects, src.expects)

    def test_claim_is_derived_from_fields(self):
        src = self.assets["flow.install"]
        d = distill_one(src, {"dep-repair"}, commit="abc123")
        claim = d.knowledge.why.claim
        self.assertIn("dep-repair", claim)
        self.assertIn("build == fixed", claim)

    def test_provenance_recorded(self):
        src = self.assets["flow.tests"]
        d = distill_one(src, {"dep-repair"}, commit="deadbeef")
        self.assertEqual(d.knowledge.origin["derived_from"], f"flow.tests@v{src.version}")
        self.assertEqual(d.knowledge.origin["commit"], "deadbeef")
        self.assertEqual(d.knowledge.origin["validated_on"], "dep-repair")

    def test_durability_is_inherited(self):
        src = Asset.from_dict({
            "id": "flow.patch", "kind": "flow", "action": {"tool": "t"},
            "writes": ["b"], "expects": {"b": "ok"}, "durability": "model_patch",
        })
        d = distill_one(src, {"x"}, [], commit="c")
        self.assertIs(d.knowledge.durability, Durability.MODEL_PATCH)
        self.assertIn("model_patch", d.knowledge.notes)

    def test_counterexample_lands_in_notes(self):
        src = self.assets["flow.install"]
        d = distill_one(src, {"dep-repair"}, ["在 cache-repair 上被采用 3 次"], commit="c")
        self.assertIn("反例", d.knowledge.notes)
        self.assertIn("cache-repair", d.knowledge.notes)


class TestCandidates(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet.load(NODES)

    def test_cross_context_ranks_first(self):
        ledger = {
            "flow.install": ReuseRecord("flow.install", "dep-repair", {"dep-repair"}, 3, 3),
            "flow.rebuild": ReuseRecord(
                "flow.rebuild", "dep-repair", {"dep-repair", "cache-repair"}, 3, 3
            ),
        }
        # install 有误进记录才会入选，且排在跨类之后
        recs = [
            TraceRecord(task_id="t", seq=0, asset_id="flow.install", deviation=True,
                        deviation_reason="flow failed"),
        ]
        picked = [aid for aid, _ in candidates(self.assets, ledger, recs)]
        self.assertEqual(picked[0], "flow.rebuild")
        self.assertIn("flow.install", picked)

    def test_single_context_without_counterexample_is_skipped(self):
        """只在出生类验证过、又没有反例的资产，蒸馏价值太低。"""
        ledger = {"flow.install": ReuseRecord("flow.install", "dep-repair", {"dep-repair"}, 3, 3)}
        self.assertEqual(candidates(self.assets, ledger), [])

    def test_unvalidated_asset_is_not_a_candidate(self):
        ledger = {"flow.obsolete": ReuseRecord("flow.obsolete", None, set(), 0, 0)}
        self.assertEqual(candidates(self.assets, ledger), [])

    def test_knowledge_assets_are_skipped(self):
        ledger = {
            "knowledge.build-uses-cmake": ReuseRecord(
                "knowledge.build-uses-cmake", "x", {"x"}, 1, 1
            )
        }
        self.assertEqual(candidates(self.assets, ledger), [])


class TestStoreDedupe(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.store = AssetStore(self.workdir)
        self.assets = AssetSet.load(NODES)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_same_source_is_not_distilled_twice(self):
        draft = distill_one(self.assets["flow.rebuild"], {"dep-repair"}, commit="c")
        self.store.save_knowledge(draft.knowledge)
        self.assertIn(draft.derived_from, self.store.knowledge_derived_from())

        # 第二次：derived_from 已在，调用方应跳过
        existing = self.store.knowledge_derived_from()
        self.assertEqual(existing[draft.derived_from], draft.knowledge.id)

    def test_fingerprint_changes_when_source_changes(self):
        a = self.assets["flow.rebuild"]
        b = Asset.from_dict(a.to_dict())
        b.version = a.version + 1
        self.assertNotEqual(
            fingerprint(distill_one(a, {"x"}, commit="c").knowledge),
            fingerprint(distill_one(b, {"x"}, commit="c").knowledge),
        )


if __name__ == "__main__":
    unittest.main()
