import unittest
from datetime import date, datetime, timedelta, timezone

from factbot import ai
from factbot.config import Settings
from factbot.pipeline import build_payload
from factbot.ranker import score_article, select_by_subject, select_top
from factbot.sources import Article, parse_feed
from factbot.store import MemoryStore
from factbot.subjects import SUBJECT_NAMES, SUBJECTS, quotas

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
    def setUp(self):
        ai._working = None  # a model that answered in an earlier test is asked first otherwise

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


class SubjectRankerTests(unittest.TestCase):
    def test_news_is_classified_into_subjects(self):
        cases = {
            "Parliament passes constitution amendment bill": "Polity",
            "RBI keeps repo rate unchanged as GDP grows": "Economy",
            "Cyclone makes landfall on Odisha coast, IMD warns": "Geography",
            "ASI finds Harappan site during excavation": "History",
            "Tiger reserve gets Ramsar wetland tag": "Environment",
            "ICMR starts vaccine trial for Nipah virus": "Biology",
            "DRDO tests Agni missile": "Defence",
        }
        for title, expected in cases.items():
            self.assertEqual(score_article(art(title, "u"), NOW).category, expected, title)

    def test_plural_keywords_and_forest_carbon_story_is_environment(self):
        a = art("Romanian oak forests store more carbon in soil",
                "u", "A study of oak forests in Romania found the soil stores carbon at depth.")
        self.assertEqual(score_article(a, NOW).category, "Environment")
        b = art("BepiColombo spacecraft sends Mercury flyby images", "u2",
                "The BepiColombo spacecraft made its final flyby of Mercury.")
        self.assertEqual(score_article(b, NOW).category, "Space")

    def test_general_politics_noise_is_not_selected(self):
        arts = [art("Prime Minister attends summit dinner", "n1", "The leaders met for talks.")]
        self.assertEqual(select_by_subject(arts, quotas(), set(), 1.5, NOW), [])

    def test_news_cap_then_evergreen_fill(self):
        news = [art(f"Parliament passes constitution amendment {w}", f"n{i}",
                    "The constitution amendment bill was passed.")
                for i, w in enumerate(["alpha", "bravo", "charlie"])]
        ever = [Article(f"Topic {i}", f"https://w/{i}", "x" * 200, None, "Wikipedia", 1.0, "Polity", True)
                for i in range(4)]
        pool = select_by_subject(news + ever, quotas(), set(), 1.5, NOW, spares=0)
        polity = [c for c in pool if c.category == "Polity"]
        self.assertEqual(len(polity), 3)                                   # quota
        self.assertEqual(sum(not c.article.evergreen for c in polity), 1)  # news_max for Polity is 1
        self.assertFalse(polity[0].article.evergreen)                      # news comes first

    def test_evergreen_bypasses_seen_filter_but_news_does_not(self):
        ever = [Article("Old topic", "https://w/old", "x" * 200, None, "Wikipedia", 1.0, "History", True)]
        news = [art("ASI finds Harappan site during excavation", "seen-news")]
        pool = select_by_subject(ever + news, quotas(), {"https://w/old", "seen-news"}, 1.5, NOW)
        links = [c.article.link for c in pool]
        self.assertIn("https://w/old", links)
        self.assertNotIn("seen-news", links)

    def test_feed_hint_breaks_ties(self):
        a = art("Report on the river and the budget", "u")
        hinted = Article(a.title, "u2", a.summary, a.published, "T", 1.0, subject="Economy")
        self.assertEqual(score_article(hinted, NOW).category, "Economy")


def evergreen_articles(per_subject=4):
    out = []
    for name in SUBJECT_NAMES:
        for i in range(per_subject):
            out.append(Article(f"{name} topic {i}", f"https://en.wikipedia.org/wiki/{name}_{i}",
                               f"{name} reference text number {i}. It is a reasonably long sentence for a card. "
                               "A second sentence follows here.", None, "Wikipedia", 1.0, name, True))
    return out


class PayloadTests(unittest.TestCase):
    def _enrich(self, s=None):
        s = s or Settings()
        return lambda pool: ai.enrich(pool, [""] * len(pool), s, None)

    def _news(self):
        return [art("ISRO PSLV satellite launch update", "https://e.com/isro",
                    "ISRO launched a PSLV rocket with a satellite. It will watch crops from orbit."),
                art("RBI keeps repo rate unchanged as GDP grows", "https://e.com/rbi",
                    "The RBI monetary policy committee held the repo rate. GDP growth stays strong.")]

    def test_one_group_per_subject_in_ring_order(self):
        payload = build_payload(Settings(), "2026-11-11", self._news() + evergreen_articles(), set(),
                                self._enrich(), NOW)
        self.assertIsNotNone(payload)
        names = [s["name"] for s in payload["subjects"]]
        self.assertEqual(names, list(SUBJECT_NAMES))          # every subject, once, in order
        self.assertEqual(len(names), len(set(names)))         # no duplicate rings ("Space, Space")
        q = quotas()
        for s in payload["subjects"]:
            self.assertEqual(s["count"], q[s["name"]])
        self.assertEqual(payload["count"], sum(q.values()))
        self.assertEqual(payload["count"], len(payload["facts"]))
        self.assertEqual(payload["status"], "published")
        self.assertEqual(payload["schema_version"], 3)

    def test_facts_ordered_and_grouped(self):
        payload = build_payload(Settings(), "2026-11-11", self._news() + evergreen_articles(), set(),
                                self._enrich(), NOW)
        facts = payload["facts"]
        self.assertEqual([f["order"] for f in facts], list(range(1, len(facts) + 1)))
        self.assertEqual([f["id"] for f in facts][:2], ["SF-20261111-1", "SF-20261111-2"])
        # facts of one subject are contiguous and numbered 1..n inside the subject
        seen_subjects = []
        for f in facts:
            if not seen_subjects or seen_subjects[-1] != f["subject"]:
                seen_subjects.append(f["subject"])
        self.assertEqual(seen_subjects, list(SUBJECT_NAMES))
        for name in SUBJECT_NAMES:
            self.assertEqual([f["subject_order"] for f in facts if f["subject"] == name],
                             list(range(1, quotas()[name] + 1)))

    def test_news_is_used_when_relevant(self):
        payload = build_payload(Settings(), "2026-11-11", self._news() + evergreen_articles(), set(),
                                self._enrich(), NOW)
        urls = [f["source_url"] for f in payload["facts"]]
        self.assertIn("https://e.com/isro", urls)
        self.assertIn("https://e.com/rbi", urls)

    def test_schema_field_names(self):
        payload = build_payload(Settings(), "2026-11-11", evergreen_articles(), set(), self._enrich(), NOW)
        self.assertIsNotNone(payload)
        expected_keys = {
            "id", "order", "subject_order", "title", "fact", "why_it_matters", "subject",
            "exam_tags", "source_name", "source_url", "source_published_at",
        }
        for f in payload["facts"]:
            self.assertTrue(expected_keys.issubset(f.keys()), f"Missing keys: {expected_keys - set(f.keys())}")
            self.assertIn(f["subject"], SUBJECT_NAMES)
            self.assertGreaterEqual(len(f["exam_tags"]), 1)
        for s in payload["subjects"]:
            self.assertTrue({"name", "emoji", "order", "count", "cover_url", "cover_color"} <= s.keys())

    def test_length_limits(self):
        payload = build_payload(Settings(), "2026-11-11", self._news() + evergreen_articles(), set(),
                                self._enrich(), NOW)
        self.assertIsNotNone(payload)
        for f in payload["facts"]:
            self.assertLessEqual(len(f["title"]), 60, f"Title too long: {f['title']}")
            self.assertLessEqual(len(f["fact"]), 150, f"Fact too long: {f['fact']}")
            self.assertLessEqual(len(f["why_it_matters"]), 90, f"Why too long: {f['why_it_matters']}")

    def test_too_few_returns_none(self):
        few = evergreen_articles(per_subject=0)[:0] + [
            Article("Only one", "https://w/1", "x" * 200, None, "Wikipedia", 1.0, "Polity", True),
            Article("Only two", "https://w/2", "x" * 200, None, "Wikipedia", 1.0, "History", True)]
        self.assertIsNone(build_payload(Settings(), "2026-11-11", few, set(), self._enrich(), NOW))

    def test_quota_holds_when_ai_moves_everything_to_one_subject(self):
        def all_space(pool):
            return [{"title": "t", "fact": "A fact that is long enough.", "why_it_matters": "w",
                     "subject": "Space", "exam_tags": ["x"], "image_query": "q"} for _ in pool]
        payload = build_payload(Settings(min_facts=1), "2026-11-11", evergreen_articles(), set(), all_space, NOW)
        self.assertEqual(payload["count"], quotas()["Space"])
        self.assertEqual([s["name"] for s in payload["subjects"]], ["Space"])

    def test_spare_replaces_a_skipped_article(self):
        def skip_first_of_each(pool):
            cards, seen = [], set()
            real = ai.enrich(pool, [""] * len(pool), Settings(), None)
            for cand, card in zip(pool, real):
                if cand.category not in seen:
                    seen.add(cand.category)
                    cards.append(None)       # AI judged the first candidate of every subject off-topic
                else:
                    cards.append(card)
            return cards
        payload = build_payload(Settings(), "2026-11-11", evergreen_articles(), set(), skip_first_of_each, NOW)
        self.assertEqual(payload["count"], sum(quotas().values()))

    def test_dedupe_30_days_for_news(self):
        store = MemoryStore()
        old_day = (date.fromisoformat("2026-11-11") - timedelta(days=29)).isoformat()
        store.save(old_day, {"status": "published", "facts": [{"source_url": "https://e.com/isro"}]})
        seen = store.recent_urls("2026-11-11", 30)
        self.assertIn("https://e.com/isro", seen)
        payload = build_payload(Settings(dedupe_days=30), "2026-11-11", self._news() + evergreen_articles(),
                                seen, self._enrich(), NOW)
        urls = [f["source_url"] for f in payload["facts"]]
        self.assertNotIn("https://e.com/isro", urls)
        self.assertIn("https://e.com/rbi", urls)

    def test_image_fallback_when_no_image_found(self):
        payload = build_payload(Settings(), "2026-11-11", evergreen_articles(), set(), self._enrich(), NOW,
                                image_fn=lambda q, ids: None)
        self.assertIsNotNone(payload)
        for f in payload["facts"]:
            self.assertNotIn("image", f)
        for s in payload["subjects"]:
            self.assertIsNone(s["cover_url"])

    def test_image_retries_with_subject_queries_and_sets_cover(self):
        asked = []

        def image_fn(query, ids):
            asked.append(query)
            if query == SUBJECTS[0].image_queries[1]:       # only the 2nd Polity fallback exists
                return {"url": "https://p/full.jpg", "thumb_url": "https://p/thumb.jpg", "avg_color": "#111111"}
            return None

        payload = build_payload(Settings(), "2026-11-11", evergreen_articles(), set(), self._enrich(), NOW,
                                image_fn=image_fn)
        polity = payload["subjects"][0]
        self.assertEqual(polity["name"], "Polity")
        self.assertEqual(polity["cover_url"], "https://p/thumb.jpg")
        self.assertEqual(polity["cover_color"], "#111111")
        self.assertLessEqual(max(asked.count(q) for q in set(asked)), polity["count"])

    def test_cleanup_old_docs(self):
        store = MemoryStore()
        old_day = (date.fromisoformat("2026-11-11") - timedelta(days=65)).isoformat()
        recent_day = (date.fromisoformat("2026-11-11") - timedelta(days=10)).isoformat()
        store.save(old_day, {"status": "published", "facts": []})
        store.save(recent_day, {"status": "published", "facts": []})
        store.cleanup_old_docs("2026-11-11", keep_days=60)
        self.assertFalse(store.exists(old_day))
        self.assertTrue(store.exists(recent_day))


class BatchingTests(unittest.TestCase):
    def test_gemini_is_called_in_batches_and_ids_map_back(self):
        pool = select_by_subject(evergreen_articles(), quotas(), set(), 1.5, NOW, spares=1)
        self.assertGreater(len(pool), ai.GEMINI_BATCH)
        calls = []

        def fake(chunk, bodies, settings, session):
            calls.append(len(chunk))
            return [{"id": i, "skip": False, "title": f"T{i}", "fact": "A fact that is long enough.",
                     "why_it_matters": "w", "subject": "Space", "exam_tags": ["x"], "image_query": "q"}
                    for i in range(1, len(chunk) + 1)]

        original, pause = ai.call_gemini, ai.GEMINI_PAUSE
        ai.call_gemini, ai.GEMINI_PAUSE = fake, 0
        try:
            cards = ai.enrich(pool, [""] * len(pool), Settings(gemini_api_key="k"), session=object())
        finally:
            ai.call_gemini, ai.GEMINI_PAUSE = original, pause
        self.assertGreater(len(calls), 1)
        self.assertTrue(all(n <= ai.GEMINI_BATCH for n in calls))
        self.assertEqual(sum(calls), len(pool))
        self.assertEqual(len(cards), len(pool))
        self.assertTrue(all(c is not None for c in cards))
        # evergreen cards keep the subject they were picked for, whatever the AI says
        self.assertEqual([c["subject"] for c in cards], [cand.category for cand in pool])

    def test_one_failed_batch_only_uses_fallback_for_its_own_articles(self):
        pool = select_by_subject(evergreen_articles(), quotas(), set(), 1.5, NOW, spares=1)
        state = {"n": 0}

        def flaky(chunk, bodies, settings, session):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("boom")
            return [{"id": i, "skip": True} for i in range(1, len(chunk) + 1)]

        original, pause = ai.call_gemini, ai.GEMINI_PAUSE
        ai.call_gemini, ai.GEMINI_PAUSE = flaky, 0
        try:
            cards = ai.enrich(pool, [""] * len(pool), Settings(gemini_api_key="k"), session=object())
        finally:
            ai.call_gemini, ai.GEMINI_PAUSE = original, pause
        first, rest = cards[:ai.GEMINI_BATCH], cards[ai.GEMINI_BATCH:]
        self.assertTrue(all(c is not None for c in first))   # fallback cards
        self.assertTrue(all(c is None for c in rest))        # AI said skip


if __name__ == "__main__":
    unittest.main()
