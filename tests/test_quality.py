"""The user's rule: every card must be a complete, self-contained fact.

A reader must never need to open the source link, so these must never reach the app:
paywall / login text, sentences cut off with "…", teasers and half-finished headlines.
"""
import unittest
from datetime import datetime, timezone

from factbot import ai
from factbot.config import Settings
from factbot.ranker import score_article
from factbot.sources import Article, fetch_body, is_boilerplate, parse_feed

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
PAYWALL = "Subscribed with another email? Logout and Login with that one."


def cand(title, summary, subject=None, evergreen=False):
    a = Article(title, "https://x/" + title[:12].replace(" ", "-"), summary,
                None if evergreen else NOW, "Test", 1.0, subject, evergreen)
    return score_article(a, NOW)


class BoilerplateTests(unittest.TestCase):
    def test_paywall_login_cookie_text_is_boilerplate(self):
        for text in (
            PAYWALL,
            "Log in to read the full story.",
            "Subscribe to continue reading this article.",
            "We use cookies to improve your experience. Accept all cookies.",
            "Already a subscriber? Sign in to continue.",
            "Click here to read more.",
        ):
            self.assertTrue(is_boilerplate(text), text)

    def test_real_sentences_are_not_boilerplate(self):
        for text in (
            "The Finance Commission is constituted under Article 280 of the Constitution.",
            "Mongabay reported that the Great Indian Bustard population fell below 150 birds.",
            "",
        ):
            self.assertFalse(is_boilerplate(text), text)

    def test_long_article_paragraph_that_mentions_login_is_kept(self):
        long_text = ("The new portal lets farmers log in to read soil health cards and download them. " * 4).strip()
        self.assertGreater(len(long_text), 220)
        self.assertFalse(is_boilerplate(long_text))

    def test_paywall_in_rss_summary_is_dropped_at_parse_time(self):
        xml = (b"<rss><channel><item><title>COP31 talks fail</title><link>https://e/1</link>"
               b"<description>Subscribed with another email? Logout and Login with that one.</description>"
               b"</item></channel></rss>")
        items = parse_feed(xml, "Hindu")
        self.assertEqual(items[0].summary, "")

    def test_fetch_body_skips_paywall_paragraphs(self):
        class Resp:
            text = ("<html><body><article>"
                    "<p>Subscribed with another email? Logout and Login with that one. Thank you for reading.</p>"
                    "<p>India's fertilizer subsidy bill could rise 15% to 2.5 trillion rupees in FY27, "
                    "near its record high, as global prices climb.</p>"
                    "</article></body></html>")

            def raise_for_status(self):
                pass

        class Session:
            def get(self, *a, **k):
                return Resp()

        body = fetch_body("https://x", Session(), 5)
        self.assertNotIn("Logout", body)
        self.assertIn("fertilizer subsidy", body)


class CardGateTests(unittest.TestCase):
    def good(self, **over):
        card = {
            "title": "Finance Commission",
            "fact": "The Finance Commission is set up under Article 280 to share taxes between the Centre and states.",
            "why_it_matters": "Note the Article, Act or constitutional body involved.",
            "exam_tags": ["Article 280"],
            "subject": "Polity",
            "image_query": "indian parliament building",
        }
        card.update(over)
        return card

    def test_complete_card_passes(self):
        self.assertTrue(ai.card_ok(self.good()))

    def test_paywall_text_is_rejected(self):
        self.assertFalse(ai.card_ok(self.good(fact=PAYWALL)))

    def test_ellipsis_anywhere_is_rejected(self):
        self.assertFalse(ai.card_ok(self.good(fact="Scientists studying ancient Moon rocks found evidence that challenges the Solar…")))
        self.assertFalse(ai.card_ok(self.good(fact="The Finance Commission is set up under Article 280 to share... taxes.")))
        self.assertFalse(ai.card_ok(self.good(title="COP31 talks fail as EU rejects deal…")))
        self.assertFalse(ai.card_ok(self.good(why_it_matters="Note the body, the year...")))

    def test_fact_must_end_like_a_sentence(self):
        self.assertFalse(ai.card_ok(self.good(fact="The Finance Commission is set up under Article 280 to share taxes between")))

    def test_too_short_or_too_long_is_rejected(self):
        self.assertFalse(ai.card_ok(self.good(fact="Too short.")))
        self.assertFalse(ai.card_ok(self.good(fact=("A very long statement about taxes " * 8).strip() + ".")))
        self.assertFalse(ai.card_ok(self.good(title="x" * 61)))
        self.assertFalse(ai.card_ok(self.good(title="Hi")))

    def test_missing_card_or_fields_rejected(self):
        self.assertFalse(ai.card_ok(None))
        self.assertFalse(ai.card_ok({}))
        self.assertFalse(ai.card_ok(self.good(title="")))


class FallbackCompletenessTests(unittest.TestCase):
    def test_paywall_only_article_is_dropped(self):
        c = cand("COP31 talks fail as EU, others reject any climate deal…", PAYWALL, subject="Environment")
        self.assertIsNone(ai.fallback_fact(c, body=PAYWALL))

    def test_teaser_cut_with_ellipsis_is_dropped(self):
        c = cand("Ancient rocks from the Moon's far side rewrite the Solar…",
                 "Scientists studying ancient rocks from the Moon's far side have uncovered surprising "
                 "evidence that challenges decades of thinking about the Solar…", subject="Space")
        self.assertIsNone(ai.fallback_fact(c))

    def test_cut_summary_uses_the_full_article_body_instead(self):
        c = cand("Fertilizer subsidy may rise", "India's fertilizer subsidy could rise sharply as global prices…",
                 subject="Economy")
        body = ("India's fertilizer subsidy bill could rise 15% to 2.5 trillion rupees in FY27, "
                "near its record high. Officials said demand is weaker.")
        card = ai.fallback_fact(c, body=body)
        self.assertIsNotNone(card)
        self.assertTrue(card["fact"].endswith("."))
        self.assertIn("15%", card["fact"])
        self.assertNotIn("…", card["fact"])

    def test_long_wikipedia_sentence_is_shortened_to_a_complete_statement(self):
        c = cand("Kakori conspiracy",
                 "The Kakori Train robbery was a train robbery that took place at Kakori, a village near Lucknow, "
                 "on 9 August 1925, during the Indian independence movement against the British Raj.",
                 subject="History", evergreen=True)
        card = ai.fallback_fact(c)
        self.assertIsNotNone(card)
        self.assertLessEqual(len(card["fact"]), 150)
        self.assertTrue(card["fact"].endswith("."))
        self.assertIn("1925", card["fact"])          # the exam-relevant date survives
        self.assertNotIn("…", card["fact"])

    def test_shortened_sentence_never_ends_on_a_dangling_word(self):
        sentence = ("The Government of India introduced the scheme in 2015 to provide pensions to workers, "
                    "and which is now run by the Ministry of Labour and Employment in many states.")
        short = ai._compress(sentence, 100)
        self.assertEqual(short, "The Government of India introduced the scheme in 2015 to provide pensions to workers.")
        # nothing sensible to keep (no verb before the first break) -> None, never a fragment
        self.assertIsNone(ai._compress("Under the Constitution of India, which is the supreme law, many things apply here.", 40))

    def test_cut_headline_loses_ellipsis_and_dangling_words(self):
        self.assertEqual(ai._clean_title("Fertilizer subsidy may rise 15% to ₹2.5 trillion even as…"),
                         "Fertilizer subsidy may rise 15% to ₹2.5 trillion")
        self.assertEqual(ai._clean_title("A complete headline"), "A complete headline")
        c = cand("Fertilizer subsidy may rise 15% to ₹2.5 trillion even as…",
                 "India's fertilizer subsidy bill could rise 15% to ₹2.5 trillion in FY27 as global prices climb.",
                 subject="Economy")
        self.assertNotIn("…", ai.fallback_fact(c)["title"])


class TagTests(unittest.TestCase):
    def test_long_title_is_not_used_as_a_clipped_tag(self):
        c = cand("Scheduled Castes and Scheduled Tribes in the Constitution of India",
                 "The Scheduled Castes and Scheduled Tribes are groups listed in the Constitution of India.",
                 subject="Polity", evergreen=True)
        card = ai.fallback_fact(c)
        for tag in card["exam_tags"]:
            self.assertNotIn("…", tag)
            self.assertLessEqual(len(tag), ai.TAG_MAX)
        self.assertIn("Polity", card["exam_tags"])

    def test_ai_tags_are_whole_or_dropped(self):
        c = cand("Finance Commission", "The Finance Commission is a body under Article 280.", subject="Polity", evergreen=True)
        item = {"title": "Finance Commission", "fact": "The Finance Commission is a body under Article 280 of the Constitution.",
                "exam_tags": ["Article 280", "A very long tag that would have to be clipped to fit the pill", "…"],
                "subject": "Polity"}
        tags = ai._normalise(item, c)["exam_tags"]
        self.assertEqual(tags, ["Article 280"])


class EnrichGateTests(unittest.TestCase):
    """The AI is trusted only when its card passes the same gate."""

    def _run(self, c, ai_item, body=""):
        original = ai.call_gemini
        ai.call_gemini = lambda *a, **k: [ai_item]
        try:
            return ai.enrich([c], [body], Settings(gemini_api_key="k"), session=object())[0]
        finally:
            ai.call_gemini = original

    def test_good_ai_card_is_used(self):
        c = cand("Finance Commission", "The Finance Commission is a body under Article 280.", subject="Polity", evergreen=True)
        card = self._run(c, {
            "id": 1, "title": "Finance Commission",
            "fact": "The Finance Commission is a constitutional body under Article 280 that shares taxes with states.",
            "why_it_matters": "Note the Article number.", "exam_tags": ["Article 280"], "subject": "Polity",
        })
        self.assertIn("shares taxes", card["fact"])

    def test_ai_card_with_ellipsis_is_replaced_by_complete_fallback(self):
        c = cand("Kakori conspiracy",
                 "The Kakori Train robbery took place near Lucknow on 9 August 1925.", subject="History", evergreen=True)
        card = self._run(c, {"id": 1, "title": "Kakori", "fact": "A famous train robbery took place near Lucknow in…",
                             "why_it_matters": "x", "subject": "History"})
        self.assertIn("9 August 1925", card["fact"])
        self.assertNotIn("…", card["fact"])

    def test_ai_card_that_is_too_long_is_not_cut_mid_sentence(self):
        c = cand("UPI", "Unified Payments Interface (UPI) is an instant payment system run by NPCI.",
                 subject="Economy", evergreen=True)
        long_fact = ("UPI is an instant payment system. " + "It also lets users send money across banks " * 6).strip()
        card = self._run(c, {"id": 1, "title": "UPI", "fact": long_fact, "why_it_matters": "NPCI runs it.",
                             "subject": "Economy"})
        self.assertTrue(ai.card_ok(card))
        self.assertTrue(card["fact"].endswith("."))

    def test_nothing_usable_means_dropped_not_published(self):
        c = cand("COP31 talks fail", PAYWALL, subject="Environment")
        self.assertIsNone(self._run(c, {"id": 1, "title": "COP31", "fact": PAYWALL, "why_it_matters": "x"}, body=PAYWALL))


class EndToEndQualityTests(unittest.TestCase):
    """A whole day built from messy inputs: nothing incomplete may be published."""

    def test_every_published_card_is_complete(self):
        from factbot.pipeline import build_payload
        from factbot.subjects import SUBJECT_NAMES

        messy_news = [
            Article("COP31 talks fail as EU rejects deal…", "https://n/1", PAYWALL, NOW, "The Hindu", 1.0, "Environment"),
            Article("Ancient Moon rocks rewrite the Solar…", "https://n/2",
                    "Scientists have found evidence that challenges decades of thinking about the Solar…",
                    NOW, "ScienceDaily", 1.0, "Space"),
            Article("ISRO PSLV places earth observation satellite in orbit", "https://n/3",
                    "ISRO launched a PSLV rocket from Sriharikota. The satellite will monitor crops.", NOW, "The Hindu", 1.0),
        ]
        wiki = [Article(f"{n} topic {i}", f"https://en.wikipedia.org/wiki/{n}_{i}",
                        f"The {n} topic {i} is a well known subject in India that is studied for competitive exams. "
                        "A second sentence adds more detail about it.", None, "Wikipedia", 1.0, n, True)
                for n in SUBJECT_NAMES for i in range(5)]
        settings = Settings()
        payload = build_payload(settings, "2026-11-25", messy_news + wiki, set(),
                                lambda pool: ai.enrich(pool, [""] * len(pool), settings, None), NOW)
        self.assertIsNotNone(payload)
        for fact in payload["facts"]:
            self.assertTrue(ai.card_ok(fact), fact)
            for field in ("title", "fact", "why_it_matters"):
                self.assertNotIn("…", fact[field])
                self.assertFalse(is_boilerplate(fact[field]), fact[field])
        urls = [f["source_url"] for f in payload["facts"]]
        self.assertNotIn("https://n/1", urls)       # paywall-only article never becomes a card
        self.assertNotIn("https://n/2", urls)       # cut-off teaser never becomes a card


class PreviewTests(unittest.TestCase):
    def test_preview_lists_subjects_cards_and_check_line(self):
        from factbot.pipeline import build_payload
        from factbot.preview import format_preview
        from factbot.subjects import SUBJECT_NAMES

        wiki = [Article(f"{n} topic {i}", f"https://en.wikipedia.org/wiki/{n}_{i}",
                        f"The {n} topic {i} is a well known subject in India that is studied for exams.",
                        None, "Wikipedia", 1.0, n, True)
                for n in SUBJECT_NAMES for i in range(5)]
        settings = Settings()
        payload = build_payload(settings, "2026-11-25", wiki, set(),
                                lambda pool: ai.enrich(pool, [""] * len(pool), settings, None), NOW)
        text = format_preview(payload)
        for name in SUBJECT_NAMES:
            self.assertIn(name.upper(), text)
        self.assertIn("FACT :", text)
        self.assertIn(f"{payload['count']}/{payload['count']} cards passed", text)
        self.assertIn("none - all rings have cards", text)

    def test_preview_reports_missing_subjects(self):
        from factbot.preview import format_preview

        payload = {"date": "2026-11-25", "facts": [], "subjects": []}
        self.assertIn("Polity", format_preview(payload))


if __name__ == "__main__":
    unittest.main()
