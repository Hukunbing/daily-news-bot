"""全链路自测：真实 RSS 采集 + mock Gemini/推送，验证解析、去重、分片、错误处理。"""
from __future__ import annotations

import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import analyzer, config, fetcher, pusher, reporter, state  # noqa: E402
from src.fetcher import NewsItem  # noqa: E402


def make_item(title, url, ts=None, source="测试源", summary="摘要内容"):
    return NewsItem(
        title=title, url=url, summary=summary,
        published="Thu, 24 Dec 2026 08:00:00 GMT",
        published_ts=ts or time.time(), source=source,
        _title_norm=fetcher._normalize_title(title),
    )


class TestFetcher(unittest.TestCase):
    def test_normalize_url(self):
        a = fetcher._normalize_url("https://a.com/news/1/?utm_source=x&id=9#top")
        b = fetcher._normalize_url("https://a.com/news/1?id=9")
        self.assertEqual(a, b)

    def test_dedup_by_title_similarity(self):
        seen_urls, seen_titles = set(), []
        i1 = make_item("苹果发布全新AI芯片M5性能提升明显", "https://a.com/1")
        i2 = make_item("苹果发布全新AI芯片M5性能提升明显！", "https://b.com/2")
        self.assertFalse(fetcher._is_duplicate(i1, seen_urls, seen_titles))
        seen_urls.add(fetcher._normalize_url(i1.url))
        seen_titles.append(i1._title_norm)
        self.assertTrue(fetcher._is_duplicate(i2, seen_urls, seen_titles))

    def test_real_rss_fetch(self):
        """真实抓取：验证至少能采集到新闻，且都在 48 小时窗口内。"""
        cat, stats = fetcher.fetch_categorized()
        self.assertGreater(stats["feeds_ok"], 0, "至少应有一个 RSS 源可用")
        total = sum(len(v) for v in cat.values())
        self.assertGreater(total, 0, "至少应采集到一条近 48 小时新闻")
        cutoff = time.time() - config.LOOKBACK_HOURS * 3600 - 60
        for items in cat.values():
            for it in items:
                self.assertGreaterEqual(it.published_ts, cutoff)
        print(f"  [真实采集] 有效源 {stats['feeds_ok']}/{stats['feeds_total']}，归类 {total} 条")


class TestAnalyzer(unittest.TestCase):
    def test_extract_json_with_codeblock(self):
        raw = '```json\n[{"title":"A","fact":"B"}]\n```'
        self.assertEqual(analyzer._extract_json(raw), [{"title": "A", "fact": "B"}])

    def test_extract_json_truncated(self):
        raw = '[{"title":"A","fact":"B"}, {"title":"C","fact":"D"'
        out = analyzer._extract_json(raw)
        self.assertEqual(len(out), 2)

    def test_analyze_degraded_without_key(self):
        cat = {"ai": [make_item("AI 新闻", "https://a.com/1")]}
        res, info = analyzer.analyze_all("", cat)
        self.assertTrue(info["degraded"])
        self.assertEqual(res["ai"], [])

    def test_analyze_success_with_mock(self):
        cat = {"ai": [make_item("AI 新闻 A", "https://a.com/1")]}
        fake = (
            '[{"title":"AI 新闻 A","fact":"事实","change":"变化",'
            '"analysis":"分析","impact":"影响","opportunity_risk":"机会风险"}]'
        )
        with patch.object(analyzer, "_call_gemini_once", return_value=fake) as m:
            res, info = analyzer.analyze_all("fake-key", cat)
            self.assertFalse(info["degraded"])
            self.assertEqual(len(res["ai"]), 1)
            self.assertEqual(res["ai"][0].url, "https://a.com/1")
            self.assertEqual(res["ai"][0].fact, "事实")
            self.assertGreaterEqual(m.call_count, 1)

    def test_analyze_model_fallback(self):
        cat = {"ai": [make_item("AI 新闻 A", "https://a.com/1")]}
        def side_effect(api_key, model, prompt):
            if model == config.GEMINI_MODELS[0]:
                raise RuntimeError("FORBIDDEN")
            return '[{"title":"AI 新闻 A","fact":"事实"}]'
        with patch.object(analyzer, "_call_gemini_once", side_effect=side_effect):
            res, info = analyzer.analyze_all("fake-key", cat)
            self.assertEqual(len(res["ai"]), 1)
            self.assertTrue(any(config.GEMINI_MODELS[1] in m for m in info["models"]))

    def test_fallback_to_zhipu_when_gemini_forbidden(self):
        """Gemini 403 时应自动切换到智谱 GLM 并成功分析。"""
        cat = {"ai": [make_item("AI 新闻 A", "https://a.com/1")]}
        good = '[{"title":"AI 新闻 A","fact":"事实","change":"变化","analysis":"分析","impact":"影响","opportunity_risk":"机会"}]'
        with patch.dict(os.environ, {"ZHIPU_API_KEY": "zhipu-fake-key"}), \
             patch.object(analyzer, "_call_gemini_once", side_effect=RuntimeError("FORBIDDEN: free tier unavailable")), \
             patch.object(analyzer, "_call_openai_once", return_value=good) as m:
            res, info = analyzer.analyze_all("gemini-fake-key", cat)
            self.assertFalse(info["degraded"])
            self.assertEqual(info["provider"], "智谱GLM")
            self.assertEqual(len(res["ai"]), 1)
            self.assertEqual(res["ai"][0].analysis, "分析")
            self.assertGreaterEqual(m.call_count, 1)

    def test_openai_compatible_error_classification(self):
        resp = type("R", (), {"status_code": 403, "text": "no free tier"})()
        with self.assertRaises(RuntimeError) as cm:
            analyzer._check_status(resp)
        self.assertTrue(str(cm.exception).startswith("FORBIDDEN"))


class TestReporter(unittest.TestCase):
    def test_report_splits_by_bytes(self):
        analyzed = {k: [] for k in ("ai", "economy")}
        categorized = {k: [] for k in ("ai", "economy")}
        big = "这是一段很长的分析文字。" * 1200
        analyzed["ai"] = [
            analyzer.AnalyzedItem("标题", "https://a.com", "源", "时间",
                                  big, big, big, big, big)
        ]
        msgs = reporter.build_report(analyzed, categorized, {"raw_items": 1, "unique_items": 1, "feeds_ok": 1, "feeds_total": 1})
        self.assertGreaterEqual(len(msgs), 1)
        for m in msgs:
            self.assertLessEqual(len(m.encode("utf-8")), config.WXPUSHER_MAX_BYTES + 3000)

    def test_degraded_report_contains_notice(self):
        msgs = reporter.build_report(
            {k: [] for k in ("ai",)}, {"ai": [make_item("原始标题", "https://a.com")]},
            {"raw_items": 1, "unique_items": 1, "feeds_ok": 1, "feeds_total": 1},
            degraded=True, degraded_reason="测试",
        )
        self.assertIn("原始标题", msgs[0])
        self.assertIn("AI 深度分析暂不可用", msgs[0])


class TestPusher(unittest.TestCase):
    def test_push_success(self):
        with patch.object(pusher, "_send_once", return_value={"code": 1000, "data": [{"code": 1000}]}) as m:
            self.assertTrue(pusher.push_html("SPT_test1234567890", ["<p>hello</p>"]))
            self.assertEqual(m.call_count, 1)

    def test_push_retry_then_success(self):
        calls = {"n": 0}
        def side_effect(spt, content, summary):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("网络抖动")
            return {"code": 1000, "data": [{"code": 1000}]}
        with patch.object(pusher, "_send_once", side_effect=side_effect):
            self.assertTrue(pusher.push_html("SPT_test1234567890", ["<p>hello</p>"]))

    def test_push_missing_spt(self):
        self.assertFalse(pusher.push_html("", ["<p>hello</p>"]))


class TestState(unittest.TestCase):
    def test_filter_unseen(self):
        it = make_item("全新标题", "https://a.com/1")
        st = {}
        fresh, st, skipped = state.filter_unseen({"ai": [it]}, st)
        self.assertEqual(len(fresh["ai"]), 1)
        fresh2, st, skipped = state.filter_unseen({"ai": [it]}, st)
        self.assertEqual(len(fresh2["ai"]), 0)
        self.assertEqual(skipped, 1)


class TestCron(unittest.TestCase):
    def test_cron_utc_to_beijing(self):
        import re
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               ".github/workflows/daily-news.yml"), encoding="utf-8") as f:
            yml = f.read()
        m = re.search(r"cron:\s*'(\d+)\s+(\d+)\s+\*\s+\*\s+\*'", yml)
        self.assertIsNotNone(m)
        minute, hour = int(m.group(1)), int(m.group(2))
        self.assertEqual((hour + 8) % 24, 8)
        self.assertEqual(minute, 15)


if __name__ == "__main__":
    unittest.main(verbosity=2)
