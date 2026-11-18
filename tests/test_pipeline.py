import unittest
from datetime import date, datetime, timedelta, timezone

from factbot import ai
from factbot.config import Settings
from factbot.pipeline import build_payload
from factbot.ranker import score_article, select_top
from factbot.sources import Article, parse_feed
from factbot.store import MemoryStore

NOW = datetime(2026, 11, 11, 0, 0, tzinfo=timezone.utc)

RSS = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <item>
      <title>ISRO launches new earth observation satellite on PSLV</title>
      <link>https://example.com/isro</link>
      <description>&lt;p&gt;ISRO&amp;#39;s PSLV placed the satellite in orbit. It will help monitor crops.&lt;/p&gt;</description>
      <pubDate>Tue, 10 Nov 2026 10:00:00 +0000</pubDate>
    </item>
    <item>
      <title></title>
      <link>https://example.com/broken</link>
    </item>
  </channel>
</rss>"""

ATOM = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>DRDO tests hypersonic missile</title>
    <link rel="alternate" href="https://example.com/drdo"/>
    <summary>Test flight succeeded.</summary>
    <updated>2026-11-10T12:00:00Z</updated>
  </entry>
</feed>"""


def art(title, link, summary="", hours_old=5, weight=1.0, source="Test"):
    return Article(title, link, summary, NOW - timedelta(hours=hours_old), source, weight)


class ParseTests(unittest.TestCase):
    def test_rss(self):
        items = parse_feed(RSS, "X")
        self.assertEqual(len(items), 1)  # empty-title item dropped
        self.assertEqual(items[0].link, "https://example.com/isro")
        self.assertNotIn("<p>", items[0].summary)
        self.assertIn("ISRO's PSLV", items[0].summary)
        self.assertIsNotNone(items[0].published)

    def test_atom(self):
        items = parse_feed(ATOM, "Y")
        self.assertEqual(items[0].link, "https://example.com/drdo")
        self.assertEqual(items[0].published.year, 2026)


BROKEN_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item>
    <title>Science & Technology: ISRO tests new engine</title>
    <link>https://example.com/dte?a=1&b=2</link>
    <description>ISRO &amp; partners tested an engine.</description>
    <pubDate>Tue, 10 Nov 2026 10:00:00 +0000</pubDate>
  </item>
</channel></rss>"""


class RepairTests(unittest.TestCase):
    def test_bare_ampersand_is_repaired(self):
        items = parse_feed(BROKEN_RSS, "DTE")
        self.assertEqual(len(items), 1)
        self.assertIn("Science & Technology", items[0].title)
        self.assertEqual(items[0].link, "https://example.com/dte?a=1&b=2")
        self.assertIn("ISRO & partners", items[0].summary)


VERY_BROKEN_RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item>
    <title>ISRO &amp; DRDO test new engine</title>
    <link>https://example.com/broken-1</link>
    <description>Cost is <5 crore & rising. <p>Unclosed paragraph</description>
    <pubDate>Tue, 10 Nov 2026 10:00:00 +0000</pubDate>
  </item>
  <item>
    <title><![CDATA[Quantum chip <fast> news]]></title>
    <link><![CDATA[https://example.com/broken-2]]></link>
    <description><![CDATA[<p>CDATA <b>summary</b> text.</p>]]></description>
  </item>
</channel></rss>"""


class LooseParserTests(unittest.TestCase):
    def test_recovers_items_when_xml_is_unfixable(self):
        items = parse_feed(VERY_BROKEN_RSS, "DTE")
        self.assertEqual([i.link for i in items], ["https://example.com/broken-1", "https://example.com/broken-2"])
        self.assertIn("crore", items[0].summary)
        self.assertIn("ISRO & DRDO", items[0].title)
        self.assertEqual(items[1].summary, "CDATA summary text.")
        self.assertIsNotNone(items[0].published)


class FallbackQualityTests(unittest.TestCase):
    def _cand(self, title, summary):
        return select_top([art(title, "u", summary)], 1, set(), 0.0, NOW)[0]

    def test_drops_truncated_sentence_and_junk_terms(self):
        cand = self._cand(
            "NASA Scientists Show How Gravitational Waves Can Reveal New Worlds",
            "The LISA observatory will detect gravitational waves caused by orbiting masses. "
            "Now two studies led by NASA astrophysicists show in new detail how LISA could reveal a new and unique…",
        )
        card = ai.fallback_fact(cand)
        self.assertTrue(card["fact"].endswith("masses."))
        self.assertNotIn("…", card["fact"])
        self.assertIn("LISA", card["exam_tags"])
        self.assertIn("NASA", card["exam_tags"])
        for junk in ("Show How", "Can Reveal", "How", "After"):
            self.assertNotIn(junk, card["exam_tags"])

    def test_fragment_without_period_gets_one(self):
        cand = self._cand("How do tokamaks work", "A tokamak confines plasma for fusion, but none makes net energy")
        self.assertTrue(ai.fallback_fact(cand)["fact"].endswith("."))


class RankerTests(unittest.TestCase):
    def test_exam_topics_beat_junk(self):
        good = score_article(art("ISRO Chandrayaan update on lunar orbit", "u1"), NOW)
        junk = score_article(art("Celebrity horoscope for Netflix fans", "u2"), NOW)
        self.assertGreater(good.score, junk.score)
        self.assertEqual(good.category, "Space")

    def test_dedupe_seen_and_similar(self):
        arts = [
            art("ISRO launches new satellite on PSLV rocket", "a"),
            art("ISRO launches new satellite on PSLV rocket today", "b"),  # near duplicate
            art("DRDO tests Agni missile", "c"),
            art("Old story about ISRO", "seen"),
        ]
        top = select_top(arts, 5, {"seen"}, min_score=1.0, now=NOW)
        links = [c.article.link for c in top]
        self.assertNotIn("seen", links)
        self.assertEqual(len([l for l in links if l in ("a", "b")]), 1)

    def test_category_variety(self):
        space_titles = [
            "ISRO PSLV puts satellite in orbit",
            "Chandrayaan lander finds lunar water ice",
            "NASA telescope spots distant galaxy",
            "Gaganyaan crew module completes test",
            "Asteroid mission returns samples to Earth",
        ]
        arts = [art(t, f"s{i}") for i, t in enumerate(space_titles)]
        arts += [art("DRDO hypersonic missile test", "d1"), art("IUCN species endangered list India", "b1")]
        top = select_top(arts, 4, set(), min_score=1.0, now=NOW)
        cats = [c.category for c in top]
        self.assertLessEqual(cats.count("Space"), 2)
        self.assertEqual(len(top), 4)


class AiFallbackTests(unittest.TestCase):
    def test_fallback_when_no_key(self):
        pool = select_top([art("ISRO PSLV satellite launch", "a", "First sentence here is long enough. Second one. Third.")],
                          1, set(), 1.0, NOW)
        cards = ai.enrich(pool, [""], Settings(), session=None)
        self.assertEqual(len(cards), 1)
        self.assertTrue(cards[0]["fact"])
        self.assertLessEqual(len(cards[0]["title"]), 60)
        self.assertLessEqual(len(cards[0]["fact"]), 150)
        self.assertLessEqual(len(cards[0]["why_it_matters"]), 90)

    def test_gemini_skip_and_invalid(self):
        pool = select_top([
            art("ISRO PSLV satellite launch", "a", "Some text about the satellite launch from ISRO today."),
            art("DRDO hypersonic missile test", "b", "Text about the DRDO missile test flight today."),
        ], 2, set(), 1.0, NOW)
        original = ai.call_gemini
        ai.call_gemini = lambda *a, **k: [
            {"id": 1, "skip": True},
            {"id": 2, "skip": False, "title": "x", "fact": "short"},  # invalid -> fallback
        ]
        try:
            cards = ai.enrich(pool, ["", ""], Settings(gemini_api_key="k"), session=object())
        finally:
            ai.call_gemini = original
        self.assertIsNone(cards[0])
        self.assertIsNotNone(cards[1])


class _FakeResp:
    def __init__(self, status, body=None):
        self.status_code, self.ok, self._body = status, status < 400, body
        self.text = str(body)

    def json(self):
        return self._body


class _FakeSession:
    def __init__(self, responses):
        self.responses, self.urls = list(responses), []

    def post(self, url, **kwargs):
        self.urls.append(url)
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _gemini_ok():
    import json
    cards = [{
        "id": 1,
        "skip": False,
        "title": "ISRO puts satellite in orbit",
        "fact": "ISRO launched a satellite on a PSLV rocket to monitor crops.",
        "why_it_matters": "PSLV is ISRO's workhorse launcher for Prelims.",
        "exam_tags": ["ISRO", "PSLV"],
        "subject": "Space",
        "image_query": "space rocket"
    }]
    return _FakeResp(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(cards)}]}}]})


class GeminiModelFallbackTests(unittest.TestCase):
    def _pool(self):
        return select_top([art("ISRO PSLV satellite launch", "a", "ISRO launched a satellite today.")], 1, set(), 1.0, NOW)

    def test_retired_model_falls_through_to_next(self):
        s = Settings(gemini_api_key="k", gemini_model="old-model")
        session = _FakeSession([_FakeResp(404), _gemini_ok()])
        cards = ai.enrich(self._pool(), [""], s, session)
        self.assertEqual(cards[0]["title"], "ISRO puts satellite in orbit")
        self.assertIn("old-model", session.urls[0])
        self.assertIn(ai.MODEL_FALLBACKS[0], session.urls[1])

    def test_all_models_gone_uses_fallback_cards(self):
        s = Settings(gemini_api_key="k")
        session = _FakeSession([_FakeResp(404)] * 10)
        cards = ai.enrich(self._pool(), [""], s, session)
        self.assertTrue(cards[0]["fact"])  # rule-based card, day not lost

    def test_timeout_falls_through_to_next_model(self):
        import requests
        s = Settings(gemini_api_key="k")
        session = _FakeSession([requests.exceptions.Timeout(), _gemini_ok()])
        cards = ai.enrich(self._pool(), [""], s, session)
        self.assertEqual(cards[0]["title"], "ISRO puts satellite in orbit")
        self.assertEqual(len(session.urls), 2)

    def test_bad_key_is_not_retried(self):
        s = Settings(gemini_api_key="k")
        session = _FakeSession([_FakeResp(400, "API key not valid")])
        ai.enrich(self._pool(), [""], s, session)
        self.assertEqual(len(session.urls), 1)


class PayloadTests(unittest.TestCase):
    def _articles(self, n):
        topics = ["ISRO PSLV satellite", "DRDO missile test", "IUCN endangered species India",
                  "ICMR vaccine trial", "CSIR graphene discovery", "IMD monsoon climate report",
                  "Quantum chip semiconductor India"]
        return [art(f"{topics[i % len(topics)]} update {i}x{i}", f"https://e.com/{i}",
                    "A reasonably long summary sentence for testing. Another one follows.") for i in range(n)]

    def test_builds_five_ordered_facts(self):
        s = Settings()
        enrich = lambda pool: ai.enrich(pool, [""] * len(pool), s, None)
        payload = build_payload(s, "2026-11-11", self._articles(7), set(), enrich, NOW)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["count"], 5)
        self.assertEqual([f["order"] for f in payload["facts"]], [1, 2, 3, 4, 5])
        self.assertEqual(payload["status"], "published")
        for f in payload["facts"]:
            self.assertTrue(f["source_url"].startswith("https://"))
            self.assertTrue(f["id"].startswith("SF-20261111-"))

    def test_schema_field_names(self):
        s = Settings()
        enrich = lambda pool: ai.enrich(pool, [""] * len(pool), s, None)
        payload = build_payload(s, "2026-11-11", self._articles(7), set(), enrich, NOW)
        self.assertIsNotNone(payload)
        expected_keys = {
            "id", "order", "title", "fact", "why_it_matters", "subject",
            "exam_tags", "source_name", "source_url", "source_published_at"
        }
        for f in payload["facts"]:
            self.assertTrue(expected_keys.issubset(set(f.keys())), f"Missing keys: {expected_keys - set(f.keys())}")

    def test_length_limits(self):
        s = Settings()
        enrich = lambda pool: ai.enrich(pool, [""] * len(pool), s, None)
        payload = build_payload(s, "2026-11-11", self._articles(7), set(), enrich, NOW)
        self.assertIsNotNone(payload)
        for f in payload["facts"]:
            self.assertLessEqual(len(f["title"]), 60, f"Title too long: {f['title']}")
            self.assertLessEqual(len(f["fact"]), 150, f"Fact too long: {f['fact']}")
            self.assertLessEqual(len(f["why_it_matters"]), 90, f"Why too long: {f['why_it_matters']}")

    def test_too_few_returns_none(self):
        s = Settings()
        enrich = lambda pool: ai.enrich(pool, [""] * len(pool), s, None)
        self.assertIsNone(build_payload(s, "2026-11-11", self._articles(2), set(), enrich, NOW))

    def test_dedupe_30_days(self):
        store = MemoryStore()
        old_day = (date.fromisoformat("2026-11-11") - timedelta(days=29)).isoformat()
        store.save(old_day, {"status": "published", "facts": [{"source_url": "https://e.com/0"}]})
        seen = store.recent_urls("2026-11-11", 30)
        self.assertIn("https://e.com/0", seen)

        s = Settings(dedupe_days=30)
        enrich = lambda pool: ai.enrich(pool, [""] * len(pool), s, None)
        payload = build_payload(s, "2026-11-11", self._articles(7), seen, enrich, NOW)
        self.assertIsNotNone(payload)
        urls = [f["source_url"] for f in payload["facts"]]
        self.assertNotIn("https://e.com/0", urls)

    def test_image_fallback(self):
        s = Settings()
        enrich = lambda pool: ai.enrich(pool, [""] * len(pool), s, None)
        payload = build_payload(s, "2026-11-11", self._articles(7), set(), enrich, NOW, image_fn=lambda q, ids: None)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["count"], 5)
        for f in payload["facts"]:
            self.assertNotIn("image", f)

    def test_cleanup_old_docs(self):
        store = MemoryStore()
        old_day = (date.fromisoformat("2026-11-11") - timedelta(days=65)).isoformat()
        recent_day = (date.fromisoformat("2026-11-11") - timedelta(days=10)).isoformat()
        store.save(old_day, {"status": "published", "facts": []})
        store.save(recent_day, {"status": "published", "facts": []})
        store.cleanup_old_docs("2026-11-11", keep_days=60)
        self.assertFalse(store.exists(old_day))
        self.assertTrue(store.exists(recent_day))


if __name__ == "__main__":
    unittest.main()
