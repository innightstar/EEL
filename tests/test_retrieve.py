import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import (  # noqa: E402
    Action, Asset, AssetKind, AssetSet, Precondition, Rationale,
)
from eel.retrieve import Query, cold_start, retrieve, tokens  # noqa: E402


def flow(aid, tool, *, reads=(), writes=(), claim="", phase=None, notes=""):
    return Asset(
        id=aid, kind=AssetKind.FLOW,
        why=Rationale(claim=claim, evidence=["t"]),
        action=Action(tool), reads=list(reads), writes=list(writes),
        entry=Precondition(all_of=[f"phase == {phase}"]) if phase else None,
        notes=notes,
    )


def route(aid, children, phase):
    return Asset(id=aid, kind=AssetKind.ROUTE,
                 why=Rationale(claim="route", evidence=["t"]),
                 entry=Precondition(all_of=[f"phase == {phase}"]),
                 children=list(children))


class TestTokens(unittest.TestCase):
    def test_cjk_by_char(self):
        self.assertIn("汇", tokens("汇总表"))

    def test_latin_by_word(self):
        self.assertIn("pivot", tokens("Pivot the table"))

    def test_case_insensitive(self):
        self.assertEqual(tokens("CSV"), tokens("csv"))


class TestRetrieve(unittest.TestCase):
    def setUp(self):
        self.assets = AssetSet(assets={
            "f.read": flow("f.read", "csv_load", reads=["workdir"], writes=["raw"],
                           claim="读取销售原始数据", phase="sales"),
            "f.pivot": flow("f.pivot", "pivot", reads=["raw"], writes=["summary"],
                            claim="按区域汇总销售额", phase="sales"),
            "f.chart": flow("f.chart", "chart_write", reads=["summary"],
                            writes=["chart"], claim="把汇总画成图表", phase="sales"),
            "f.other": flow("f.other", "vocab_clean", reads=["workdir"],
                            writes=["text"], claim="清洗文本语料", phase="nlp"),
            "r.sales": route("r.sales", ["f.read", "f.pivot"], "sales"),
        }, roots=["r.sales"])

    def test_phase_match_returns_only_that_class(self):
        hits = retrieve(self.assets, Query(task_class="sales", k=10))
        ids = {h.asset_id for h in hits}
        self.assertIn("f.pivot", ids)
        self.assertNotIn("f.other", ids, "别的任务类不该被取回")

    def test_missing_inputs_excluded(self):
        # 声明可用句柄后，读不到输入的流应当被排除：f.chart 要 summary，当前只有 raw
        hits = retrieve(self.assets, Query(task_class="sales",
                                           available={"raw"}, k=10))
        ids = {h.asset_id for h in hits}
        self.assertNotIn("f.chart", ids)
        self.assertIn("f.read", ids, "workdir 是外部句柄，永远可用")

    def test_semantic_ranking_puts_relevant_first(self):
        hits = retrieve(self.assets, Query(task_class="sales", text="汇总销售额",
                                           available={"raw", "summary"}, k=3))
        self.assertTrue(hits)
        self.assertEqual(hits[0].asset_id, "f.pivot")

    def test_blacklist_excludes_failed_assets(self):
        hits = retrieve(self.assets, Query(task_class="sales", k=10,
                                           blacklist={"f.pivot"}))
        self.assertNotIn("f.pivot", {h.asset_id for h in hits})

    def test_empty_result_is_allowed(self):
        hits = retrieve(self.assets, Query(task_class="unknown", k=10))
        self.assertEqual(hits, [], "取不到是正常结果，不是异常")

    def test_cost_is_reported_and_used_as_tiebreak(self):
        hits = retrieve(self.assets, Query(task_class="sales", k=10,
                                           available={"raw", "summary"}))
        self.assertTrue(all(h.cost >= 0 for h in hits))
        costs = [h.cost for h in hits]
        self.assertEqual(costs, sorted(costs) if len(set(costs)) > 1 else costs)

    def test_cold_start_finds_nearest_by_text(self):
        best = cold_start(self.assets, "report-v2", "把汇总画成图表")
        self.assertTrue(best)
        self.assertEqual(best[0].asset_id, "f.chart",
                         "新任务类应按语义找到最接近的流")


if __name__ == "__main__":
    unittest.main()
