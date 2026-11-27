import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.skillhub import (  # noqa: E402
    STABLE_FIELDS,
    UNSTABLE_FIELDS,
    UnstableFieldUsed,
    corpus_stats,
    from_api_record,
    parse_page,
    rank_by,
)


# 下面这些是 **2026-11-28 实际请求返回的真实记录**（已裁剪到需要的字段）。
# `score` 故意原样保留，用来证明规范化会把它丢掉。
RAW = [
    {"slug": "maa-daily", "name": "MAA 明日方舟日常", "category": "ai-agent",
     "description_zh": "指导 Agent 使用 MAA 的 maa-cli 执行日常。",
     "downloads": 237, "stars": 0, "installs": 0, "version": "0.1.13",
     "source": "community", "labels": {"requires_api_key": "false"},
     "verified": False, "updated_at": 1795805592404, "score": 27.5929},
    {"slug": "partition-wall-engineering-tender-opportunity-radar",
     "name": "隔墙工程招投标商机雷达", "category": "business-ops",
     "description_zh": "由世舶招投标数据 API 提供全国公告。",
     "downloads": 8418, "stars": 0, "installs": 0, "version": "1.0.0",
     "source": "enterprise", "labels": {"requires_api_key": "true"},
     "verified": False, "publisher": {"verified": True}, "updated_at": 1795805532497,
     "score": 980.07},
    {"slug": "cultivated-land-quality-improvement-bid-radar",
     "name": "耕地提质改造招投标商机雷达", "category": "business-ops",
     "description_zh": "围绕耕地提质改造的招标。", "downloads": 11650, "stars": 0,
     "installs": 0, "version": "1.0.0", "source": "enterprise",
     "labels": {"requires_api_key": "true"}, "verified": False,
     "publisher": {"verified": True}, "updated_at": 1795805532492, "score": 1356.36},
    {"slug": "handling-services-tender-opportunity-radar",
     "name": "搬运服务招投标采购机会雷达", "category": "business-ops",
     "description_zh": "搬运服务采购公告。", "downloads": 6252, "stars": 0,
     "installs": 0, "version": "1.0.0", "source": "enterprise",
     "labels": {"requires_api_key": "true"}, "verified": False,
     "publisher": {"verified": True}, "updated_at": 1795805532484, "score": 727.89},
    {"slug": "xlsx-data-wizard-cn", "name": "Excel数据向导",
     "category": "office-efficiency", "description_zh": "Excel 数据处理向导。",
     "downloads": 4326, "stars": 0, "installs": 0, "version": "1.0.0",
     "source": "community", "labels": {"requires_api_key": "false"},
     "verified": False, "updated_at": 1795805532479, "score": 503.66},
    {"slug": "gongwen-writting-2", "name": "秘书材料星公文写作-妙笔skill",
     "category": "office-efficiency", "description_zh": "公文写作技能。",
     "downloads": 857876, "stars": 52, "installs": 0, "version": "1.0.71",
     "source": "enterprise", "labels": {"requires_api_key": "true"},
     "verified": False, "publisher": {"verified": True},
     "updated_at": 1795805532423, "score": 100000},
    {"slug": "humanizer-zh-op7418", "name": "Humanizer Zh",
     "category": "content-creation", "description_zh": "去除文本中的 AI 生成痕迹。",
     "downloads": 62759, "stars": 1, "installs": 20, "version": "1.0.0",
     "source": "clawhub", "labels": {"requires_api_key": "false"},
     "verified": False, "updated_at": 1795805532397, "score": 7309.10},
    {"slug": "06-tts-voice", "name": "06 Tts Voice", "category": "design-media",
     "description_zh": "将短剧对话转换为多角色情感化 TTS 音频。",
     "downloads": 1806, "stars": 1, "installs": 27, "version": "1.0.3",
     "source": "clawhub", "labels": {"requires_api_key": "true"},
     "verified": False, "updated_at": 1795805532390, "score": 212.59},
]


class TestNormalize(unittest.TestCase):
    def test_requires_api_key_is_parsed_from_string(self):
        rec = from_api_record(RAW[0])
        self.assertFalse(rec.requires_api_key)
        self.assertTrue(from_api_record(RAW[1]).requires_api_key)

    def test_self_contained_inverse(self):
        self.assertTrue(from_api_record(RAW[0]).self_contained)
        self.assertFalse(from_api_record(RAW[1]).self_contained)

    def test_score_is_dropped(self):
        rec = from_api_record(RAW[5])
        self.assertNotIn("score", rec.to_dict())
        self.assertNotIn("score", [f.name for f in SkillRecordFields()])

    def test_publisher_and_skill_verified_are_separate(self):
        rec = from_api_record(RAW[1])
        self.assertTrue(rec.publisher_verified)
        self.assertFalse(rec.skill_verified)

    def test_missing_fields_are_tolerated(self):
        rec = from_api_record({"slug": "x", "name": "X", "category": "c"})
        self.assertEqual(rec.downloads, 0)
        self.assertFalse(rec.requires_api_key)
        self.assertEqual(rec.description_zh, "")


def SkillRecordFields():
    from dataclasses import fields

    from eel.skillhub import SkillRecord

    return fields(SkillRecord)


class TestParsePage(unittest.TestCase):
    def test_ok_payload(self):
        payload = {"code": 0, "message": "success",
                   "data": {"total": 243271, "skills": RAW[:3]}}
        records, total = parse_page(payload)
        self.assertEqual(total, 243271)
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0].slug, "maa-daily")

    def test_accepts_json_string(self):
        import json

        payload = json.dumps({"code": 0, "data": {"total": 1, "skills": RAW[:1]}})
        records, total = parse_page(payload)
        self.assertEqual((len(records), total), (1, 1))

    def test_nonzero_code_raises(self):
        with self.assertRaises(ValueError):
            parse_page({"code": 401, "message": "unauthorized"})


class TestRanking(unittest.TestCase):
    def setUp(self):
        self.records = [from_api_record(r) for r in RAW]

    def test_score_cannot_be_used_for_ranking(self):
        with self.assertRaises(UnstableFieldUsed):
            rank_by(self.records, "score")

    def test_unknown_field_rejected(self):
        with self.assertRaises(KeyError):
            rank_by(self.records, "not_a_field")

    def test_rank_by_downloads(self):
        ranked = rank_by(self.records, "downloads")
        self.assertEqual(ranked[0].slug, "gongwen-writting-2")
        self.assertEqual(ranked[-1].slug, "maa-daily")

    def test_field_lists_are_disjoint(self):
        self.assertFalse(set(STABLE_FIELDS) & set(UNSTABLE_FIELDS))


class TestCorpusStats(unittest.TestCase):
    def setUp(self):
        self.records = [from_api_record(r) for r in RAW]

    def test_counts(self):
        stats = corpus_stats(self.records, total=243271)
        self.assertEqual(stats.n, 8)
        self.assertEqual(stats.total, 243271)
        self.assertEqual(stats.requires_key, 5)
        self.assertEqual(stats.self_contained, 3)
        self.assertAlmostEqual(stats.self_contained_ratio, 3 / 8)

    def test_sources_and_categories(self):
        stats = corpus_stats(self.records)
        self.assertEqual(stats.sources["enterprise"], 4)
        self.assertEqual(stats.sources["community"], 2)
        self.assertEqual(stats.sources["clawhub"], 2)
        self.assertEqual(stats.categories["business-ops"], 3)

    def test_download_quantiles(self):
        stats = corpus_stats(self.records)
        self.assertEqual(stats.downloads_max, 857876)
        self.assertLessEqual(stats.downloads_p50, stats.downloads_p90)

    def test_long_tail_is_visible(self):
        """真实分布极不均匀：最大 857876，最小 237，差三个数量级。"""
        stats = corpus_stats(self.records)
        self.assertGreater(stats.downloads_max / max(min(r.downloads for r in self.records), 1), 100)

    def test_describe_renders(self):
        text = corpus_stats(self.records, 243271).describe()
        self.assertIn("自包含", text)
        self.assertIn("类目 top5", text)


if __name__ == "__main__":
    unittest.main()
