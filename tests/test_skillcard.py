import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.skillcard import (  # noqa: E402
    DOCS,
    EXECUTED,
    LISTING,
    CoverageTask,
    SkillCard,
    coverage,
    evidence_caveat,
    load_cards,
    matrix_text,
)


def _card(**kw):
    base = dict(
        id="x", name="X", source="https://example.com/x",
        evidence=LISTING, domain="code", produces=["build_ok"],
    )
    base.update(kw)
    return SkillCard(**base)


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"sk-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


class TestCardValidation(unittest.TestCase):
    def test_unknown_evidence_rejected(self):
        with self.assertRaises(ValueError):
            _card(evidence="vibes")

    def test_missing_source_rejected(self):
        with self.assertRaises(ValueError):
            _card(source="")

    def test_missing_domain_rejected(self):
        with self.assertRaises(ValueError):
            _card(domain="")

    def test_claim_strength_follows_evidence(self):
        self.assertEqual(_card(evidence=EXECUTED).claim_strength, "能力")
        self.assertEqual(_card(evidence=DOCS).claim_strength, "声明")
        self.assertEqual(_card(evidence=LISTING).claim_strength, "存在性与命名意图")


class TestCoverage(unittest.TestCase):
    def test_subset_semantics(self):
        card = _card(produces=["build_ok", "tests_pass"])
        self.assertTrue(card.covers(["build_ok"]))
        self.assertTrue(card.covers(["build_ok", "tests_pass"]))
        self.assertFalse(card.covers(["build_ok", "deploy"]))

    def test_empty_requirement_is_not_covered(self):
        """没有要求的任务不该算"自动覆盖"。"""
        self.assertFalse(_card().covers([]))

    def test_out_of_domain_is_na_not_zero(self):
        rows = coverage([_card(domain="art")], [CoverageTask("t", "code", ["build_ok"])])
        self.assertIsNone(rows[0].score)
        self.assertFalse(rows[0].applicable)
        self.assertIn("N/A", rows[0].describe())

    def test_partial_coverage_counts(self):
        tasks = [
            CoverageTask("a", "code", ["build_ok"]),
            CoverageTask("b", "code", ["build_ok", "tests_pass"]),
        ]
        rows = coverage([_card(produces=["build_ok"])], tasks)
        self.assertEqual(rows[0].score, 0.5)
        self.assertEqual(rows[0].missed, ["b"])

    def test_applicable_rows_sort_first(self):
        applicable = _card(id="ok", name="ok", domain="code", produces=["build_ok"])
        na = _card(id="na", name="na", domain="art")
        rows = coverage([na, applicable], [CoverageTask("t", "code", ["build_ok"])])
        self.assertEqual([r.card.id for r in rows], ["ok", "na"])

    def test_matrix_text_renders(self):
        text = matrix_text(coverage([_card()], [CoverageTask("t", "code", ["build_ok"])]))
        self.assertIn("1/1", text)


class TestEvidenceCaveat(unittest.TestCase):
    def test_mixed_evidence_disclaims_execution(self):
        text = evidence_caveat([_card(evidence=EXECUTED), _card(evidence=LISTING)])
        self.assertIn("不含任何执行结果", text)

    def test_all_executed_is_the_only_strong_case(self):
        self.assertIn("可谈能力", evidence_caveat([_card(evidence=EXECUTED)]))


class TestShippedCards(unittest.TestCase):
    def setUp(self):
        self.cards = load_cards(ROOT / "data" / "skills")

    def test_cards_load_and_are_valid(self):
        self.assertGreaterEqual(len(self.cards), 8)
        for card in self.cards:
            self.assertTrue(card.source)
            self.assertTrue(card.domain)

    def test_only_our_own_agent_is_executed(self):
        """这条把"我们没执行外部 skill"钉成测试，防止将来被悄悄夸大。"""
        executed = [c.id for c in self.cards if c.evidence == EXECUTED]
        self.assertEqual(executed, ["eel-dep-repair"])

    def test_external_cards_cite_a_github_source(self):
        for card in self.cards:
            if card.evidence == EXECUTED:
                continue
            self.assertIn("github.com", card.source, card.id)


if __name__ == "__main__":
    unittest.main()
