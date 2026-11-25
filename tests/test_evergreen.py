import unittest
from collections import Counter

from factbot import evergreen
from factbot.subjects import (
    SUBJECT_NAMES, SUBJECTS, canonical_subject, news_caps, quotas,
)

LONG = "This is a reasonably long reference paragraph about the topic. " * 4


class FakeResp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body
        self.ok = status < 400

    def json(self):
        return self._body


class FakeWiki:
    """Pretends to be requests.Session for the two Wikipedia endpoints."""

    def __init__(self, missing=(), disambig=(), short=(), onthisday=None, fail_all=False):
        self.missing, self.disambig, self.short = set(missing), set(disambig), set(short)
        self.onthisday, self.fail_all = onthisday, fail_all
        self.urls: list[str] = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        if self.fail_all:
            raise ConnectionError("offline")
        if "/feed/onthisday/" in url:
            return FakeResp(200, self.onthisday) if self.onthisday else FakeResp(404)
        title = url.rsplit("/", 1)[-1]
        if title in self.missing:
            return FakeResp(404)
        if title in self.disambig:
            return FakeResp(200, {"type": "disambiguation", "title": title, "extract": LONG})
        if title in self.short:
            return FakeResp(200, {"type": "standard", "title": title, "extract": "Tiny."})
        return FakeResp(200, {"type": "standard", "title": title.replace("_", " "), "extract": LONG})


TOPICS = {
    "Polity": [f"Polity Topic {i}" for i in range(8)],
    "History": [f"History Topic {i}" for i in range(8)],
}


class TopicUrlTests(unittest.TestCase):
    def test_url_encoding(self):
        self.assertEqual(evergreen.topic_url("Article 370 of the Constitution of India"),
                         "https://en.wikipedia.org/wiki/Article_370_of_the_Constitution_of_India")
        self.assertIn("_(satellite)", evergreen.topic_url("Aryabhata (satellite)"))
        self.assertIn("%2F", evergreen.topic_url("HIV/AIDS"))          # '/' must not split the path
        self.assertIn("Scorp%C3%A8ne", evergreen.topic_url("Scorpène-class submarine"))


class OrderingTests(unittest.TestCase):
    def test_order_is_stable_between_runs(self):
        a = evergreen.ordered_titles("Polity", TOPICS["Polity"], set())
        b = evergreen.ordered_titles("Polity", TOPICS["Polity"], set())
        self.assertEqual(a, b)
        self.assertEqual(sorted(a), sorted(TOPICS["Polity"]))

    def test_unused_topics_come_first(self):
        first = evergreen.ordered_titles("Polity", TOPICS["Polity"], set())
        seen = {evergreen.topic_url(t) for t in first[:3]}
        again = evergreen.ordered_titles("Polity", TOPICS["Polity"], seen)
        self.assertEqual(set(again[-3:]), set(first[:3]))      # used ones pushed to the end
        self.assertEqual(again[:5], first[3:])                 # unused keep their order

    def test_consecutive_days_never_repeat_until_bank_is_used(self):
        seen: set[str] = set()
        picked: list[str] = []
        for _ in range(4):                                     # 4 "days" x 2 topics = all 8
            day = evergreen.ordered_titles("Polity", TOPICS["Polity"], seen)[:2]
            picked += day
            seen |= {evergreen.topic_url(t) for t in day}
        self.assertEqual(len(set(picked)), 8)


class FetchSummaryTests(unittest.TestCase):
    def test_good_page(self):
        art = evergreen.fetch_summary("Lok Sabha", FakeWiki(), 5, "Polity")
        self.assertEqual(art.title, "Lok Sabha")
        self.assertEqual(art.link, "https://en.wikipedia.org/wiki/Lok_Sabha")
        self.assertTrue(art.evergreen)
        self.assertEqual((art.subject, art.source, art.published), ("Polity", "Wikipedia", None))

    def test_404_disambiguation_and_stub_are_skipped(self):
        wiki = FakeWiki(missing={"Gone"}, disambig={"Mercury"}, short={"Stub"})
        for title in ("Gone", "Mercury", "Stub"):
            self.assertIsNone(evergreen.fetch_summary(title, wiki, 5, "Science"), title)

    def test_network_error_is_swallowed(self):
        self.assertIsNone(evergreen.fetch_summary("Lok Sabha", FakeWiki(fail_all=True), 5, "Polity"))


class OnThisDayTests(unittest.TestCase):
    def _event(self, year, text, extract="", url="https://en.wikipedia.org/wiki/X"):
        return {"year": year, "text": text,
                "pages": [{"extract": extract, "content_urls": {"desktop": {"page": url}}}]}

    def test_only_indian_events_are_used_and_newest_first(self):
        data = {"events": [
            self._event(1066, "Battle of Hastings is fought in England."),
            self._event(1857, "Rebels reach Delhi during the Indian Rebellion.", url="https://en.wikipedia.org/wiki/A"),
            self._event(1947, "India becomes independent from the British Empire.", url="https://en.wikipedia.org/wiki/B"),
            self._event(1890, "Wars against the American Indian tribes continue.", url="https://en.wikipedia.org/wiki/C"),
        ]}
        got = evergreen.fetch_on_this_day("2026-08-15", FakeWiki(onthisday=data), 5, limit=2)
        self.assertEqual([a.link for a in got], ["https://en.wikipedia.org/wiki/B", "https://en.wikipedia.org/wiki/A"])
        self.assertTrue(all(a.subject == "History" and a.evergreen for a in got))
        self.assertIn("15 August 1947", got[0].summary)

    def test_failure_returns_empty(self):
        self.assertEqual(evergreen.fetch_on_this_day("2026-08-15", FakeWiki(), 5), [])   # HTTP 404
        self.assertEqual(evergreen.fetch_on_this_day("2026-08-15", FakeWiki(fail_all=True), 5), [])


class FetchEvergreenTests(unittest.TestCase):
    def test_fills_quota_plus_spares_per_subject(self):
        arts = evergreen.fetch_evergreen("2026-11-25", {"Polity": 3, "History": 2}, set(), FakeWiki(), 5,
                                         spares=1, topics=TOPICS)
        by = Counter(a.subject for a in arts)
        self.assertEqual(by, {"Polity": 4, "History": 3})

    def test_bad_topics_are_skipped_and_replaced(self):
        order = evergreen.ordered_titles("Polity", TOPICS["Polity"], set())
        bad = {evergreen.topic_url(t).rsplit("/", 1)[-1] for t in order[:2]}
        arts = evergreen.fetch_evergreen("2026-11-25", {"Polity": 3}, set(), FakeWiki(missing=bad), 5,
                                         spares=0, topics={"Polity": TOPICS["Polity"]})
        self.assertEqual(len(arts), 3)
        self.assertFalse({a.link.rsplit("/", 1)[-1] for a in arts} & bad)

    def test_seen_topics_are_not_fetched_again(self):
        order = evergreen.ordered_titles("Polity", TOPICS["Polity"], set())
        seen = {evergreen.topic_url(t) for t in order[:5]}
        arts = evergreen.fetch_evergreen("2026-11-25", {"Polity": 3}, seen, FakeWiki(), 5, spares=0,
                                         topics={"Polity": TOPICS["Polity"]})
        self.assertFalse({a.link for a in arts} & seen)

    def test_bank_exhausted_reuses_old_topics_instead_of_failing(self):
        seen = {evergreen.topic_url(t) for t in TOPICS["Polity"]}
        arts = evergreen.fetch_evergreen("2026-11-25", {"Polity": 3}, seen, FakeWiki(), 5, spares=0,
                                         topics={"Polity": TOPICS["Polity"]})
        self.assertEqual(len(arts), 3)

    def test_offline_returns_nothing_without_raising(self):
        arts = evergreen.fetch_evergreen("2026-11-25", {"Polity": 3}, set(), FakeWiki(fail_all=True), 5,
                                         topics=TOPICS)
        self.assertEqual(arts, [])

    def test_outage_stops_after_a_few_errors_not_after_every_subject(self):
        wiki = FakeWiki(fail_all=True)
        many = {s: [f"{s} {i}" for i in range(30)] for s in ("Polity", "History", "Geography", "Economy")}
        arts = evergreen.fetch_evergreen("2026-11-25", {s: 3 for s in many}, set(), wiki, 5, topics=many)
        self.assertEqual(arts, [])
        topic_calls = [u for u in wiki.urls if "/page/summary/" in u]
        self.assertLessEqual(len(topic_calls), evergreen.OUTAGE_ERRORS)

    def test_a_few_404s_do_not_trigger_the_outage_breaker(self):
        bad = {f"Polity_{i}" for i in range(10)}                       # 404s are not connection errors
        topics = {"Polity": [f"Polity {i}" for i in range(10)] + ["Good one"]}
        arts = evergreen.fetch_evergreen("2026-11-25", {"Polity": 1}, set(), FakeWiki(missing=bad), 5,
                                         spares=0, topics=topics, extra_attempts=20)
        self.assertEqual([a.title for a in arts], ["Good one"])

    def test_request_count_is_bounded(self):
        wiki = FakeWiki(missing={"x"}, fail_all=True)
        evergreen.fetch_evergreen("2026-11-25", {"Polity": 3}, set(), wiki, 5, spares=1,
                                  topics={"Polity": [f"T{i}" for i in range(500)]})
        self.assertLessEqual(len(wiki.urls), 3 + 1 + 4)       # want + extra_attempts


class TopicsFileTests(unittest.TestCase):
    """Guards the real topics.json against typos."""

    def setUp(self):
        self.topics = evergreen.load_topics()

    def test_every_subject_has_enough_topics(self):
        for subject in SUBJECT_NAMES:
            days_of_content = len(self.topics.get(subject, [])) / quotas()[subject]
            self.assertGreaterEqual(days_of_content, 20, f"{subject} bank lasts only {days_of_content:.0f} days")

    def test_no_unknown_subjects_or_duplicates(self):
        import json
        raw = json.load(open(evergreen.TOPICS_PATH, encoding="utf-8"))
        self.assertTrue(set(raw) <= set(SUBJECT_NAMES))
        everything = [t for titles in raw.values() for t in titles]
        self.assertEqual([t for t, n in Counter(everything).items() if n > 1], [])
        self.assertTrue(all(t == t.strip() and t for t in everything))


class SubjectsTests(unittest.TestCase):
    def test_ring_names_are_unique(self):
        self.assertEqual(len(SUBJECT_NAMES), len(set(SUBJECT_NAMES)))

    def test_hints_fit_the_card_limit(self):
        for s in SUBJECTS:
            self.assertLessEqual(len(s.hint), 90, s.name)
            self.assertGreaterEqual(len(s.image_queries), 3, s.name)

    def test_old_names_map_to_new_subjects(self):
        self.assertEqual(canonical_subject("Physics"), "Science")
        self.assertEqual(canonical_subject("chemistry"), "Science")
        self.assertEqual(canonical_subject("Health"), "Biology")
        self.assertEqual(canonical_subject("Indian Polity"), "Polity")
        self.assertEqual(canonical_subject("Modern History"), "History")
        self.assertEqual(canonical_subject("polity"), "Polity")
        self.assertIsNone(canonical_subject("Cooking"))
        self.assertEqual(canonical_subject(None, default="Science"), "Science")

    def test_quota_override_and_news_caps(self):
        self.assertTrue(all(v == 2 for v in quotas(2).values()))
        self.assertTrue(all(news_caps(1)[n] <= 1 for n in SUBJECT_NAMES))
        self.assertTrue(all(news_caps()[s.name] <= s.quota for s in SUBJECTS))


if __name__ == "__main__":
    unittest.main()
