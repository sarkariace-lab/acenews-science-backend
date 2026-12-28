"""The comparison of a story with its source. All texts are made up."""
from datetime import date, datetime, timezone
from types import SimpleNamespace as Obj

import pytest

from acenews import editor as E
from factbot import ai
from factbot import guarded as G
from factbot import proofread as P
from factbot.wording import StoryGuard

SOURCE = ("Health Minister Arun Varma on Sunday said that a schoolboy from Rampur district, who was thought to have "
          "caught the river virus, tested negative. His samples went to the national laboratory in Pune on December 23. "
          "The virus spreads from bats to people, and about 40 to 75 per cent of patients die, the World Health "
          "Organization says.")
WRONG = {"title": "Arun Varma Virus Test Confirmation", "why_it_matters": None, "key_takeaway": None, "exam_relevant": True,
         "fact": "A laboratory in Pune confirmed a positive result for the patient Arun Varma on 23 December.", "hi": {"title": "x"}}
RIGHT = {"id": 0, "subject": "river virus", "evidence": "who was thought to have caught the river virus, tested negative",
         "problem": "the test was negative, the minister is no patient", "title": "No River Virus Case in Rampur District",
         "fact": "A boy from Rampur does not have the river virus, the health minister said on 27 December 2026.",
         "why_it_matters": "Bats carry this virus; it kills 40% to 75% of patients.", "usable": True}


def source(text=SOURCE, published="2026-12-28T04:28:43+00:00", title="Boy from Rampur tests negative for river virus"):
    return {"text": text, "guard": StoryGuard(title, text), "published": published}


def asks(*rounds):
    """A model that gives these answers one after the other. asks(...).seen: what it was asked."""
    rounds = list(rounds)

    def ask(prompt, records, schema=None):
        ask.seen.append((prompt, records))
        return {a["id"]: a for a in (rounds.pop(0) if rounds else [])}

    ask.seen = []
    return ask


def test_a_story_that_says_the_opposite_is_corrected():
    ask = asks([RIGHT])
    card, = P.compare([WRONG], [source()], ask)
    assert card["fact"] == RIGHT["fact"] and card["title"] == RIGHT["title"] and card["exam_relevant"]
    assert card["key_takeaway"] == card["why_it_matters"] == RIGHT["why_it_matters"] and "hi" not in card
    record = ask.seen[0][1][0]
    assert record["published"] == "Monday, 28 December 2026" and "tested negative" in record["source"]
    assert WRONG["title"] == "Arun Varma Virus Test Confirmation" and "hi" in WRONG      # the old card is not touched


@pytest.mark.parametrize("change, reason", [
    ({"evidence": "the boy is healthy and went home"}, "evidence"),
    ({"fact": "A boy from Rampur does not have the river virus, which kills 90% of patients in the district."}, "number 90"),
    ({"fact": "A boy from Rampur does not have the river virus, the minister said in the city of Lucknow."}, "Lucknow"),
    ({"fact": "He does not have it."}, "characters"),
    ({"fact": "Health Minister Arun Varma on Sunday said that a schoolboy from Rampur district is healthy."}, "other words"),
    ({"title": "Rampur — negative virus test"}, "headline"),
    ({"title": "Boy from Rampur tests negative for the river virus"}, "other words"),
    ({"title": "River Virus Suspected in Rampur, Test Negative"}, "headline"),
    ({"title": "River Virus Suspected in the District of Rampur, but the Test Is Negative"}, "60"),
])
def test_an_answer_that_does_not_hold_is_sent_back_with_the_reason(change, reason):
    ask = asks([{**RIGHT, **change}], [RIGHT])
    card, = P.compare([WRONG], [source()], ask)
    assert card["fact"] == RIGHT["fact"] and len(ask.seen) == 2
    again = ask.seen[1][1][0]
    assert reason in again["refused"] and again["answer"]["title"] and P.RETRY in ask.seen[1][0]


def test_only_what_nobody_can_correct_is_taken_out(caplog):
    caplog.set_level("INFO")
    bad = {**RIGHT, "fact": "The boy is ill, 99 people met him, and all of them are in quarantine for weeks."}
    assert P.compare([WRONG], [source()], asks([bad], [bad])) == [None]
    assert "taken out" in caplog.text
    # nobody said that the story is wrong: it stays, also without any answer
    assert P.compare([WRONG], [source()], asks([{**bad, "problem": ""}], [{**bad, "problem": ""}])) == [WRONG]
    assert P.compare([WRONG], [source()], asks()) == [WRONG]
    assert P.compare([WRONG], [source()], asks([{**RIGHT, "usable": False}])) == [None]
    assert P.compare([None, WRONG], [source(), source(text="")], asks()) == [None, WRONG]


def test_a_doubtful_takeaway_is_left_out():
    card, = P.compare([WRONG], [source()], asks([{**RIGHT, "why_it_matters": "The virus killed 500 people in Kerala."}]))
    assert card["fact"] == RIGHT["fact"] and card["why_it_matters"] is card["key_takeaway"] is None


def test_a_right_story_stays_word_for_word(caplog):
    caplog.set_level("INFO")
    good = {**WRONG, **{k: RIGHT[k] for k in P.SIZES}}
    assert P.compare([good], [source()], asks([{**RIGHT, "problem": ""}])) == [good]
    assert "proofreading: right 1" in caplog.text


def test_many_stories_go_in_small_groups():
    ask = asks(*[[{**RIGHT, "id": i} for i in range(n, min(n + P.STORIES_A_REQUEST, 12))] for n in range(0, 12, P.STORIES_A_REQUEST)])
    cards = P.compare([WRONG] * 12, [source()] * 12, ask)
    assert [len(records) for _, records in ask.seen] == [5, 5, 2] and all(c["title"] == RIGHT["title"] for c in cards)


def test_numbers_are_compared_and_not_their_spelling():
    assert P.figures("6%, 2,600 crore and 80-90") == P.figures("six per cent of 2600, 80 to 90") == {"6", "2600", "80", "90"}
    assert P.figures("one of the seventeen") == {"17"}
    assert P.figures("sixty-eight per cent, twenty and seventy-five") == {"68", "20", "75"}
    assert P.shares("over half of them, two-thirds") >= {"50", "67"} and not P.shares("a halfway house")
    assert P.figures("three out of four") == P.figures("nearly three-fourths")
    day = date(2026, 12, 28)
    assert not P.figures(P._without_dates("on 27 December 2026, or December 25, or in 2027", day))
    assert P.figures(P._without_dates("on 3 December 2024", day)) == {"3", "2024"}
    assert P.day_of("2026-12-27T20:00:00+00:00") == P.day_of(datetime(2026, 12, 27, 20, tzinfo=timezone.utc)) == day
    assert P.day_of(None) is None and P.day_of("yesterday") is None


def test_the_proof_and_the_name():
    assert P.quoted("caught the river virus ... tested negative. His samples went", SOURCE)
    assert not P.quoted("the boy was healthy and nobody caught anything", SOURCE) and not P.quoted("the virus", SOURCE)
    bill = "Tobacco Board (Amendment) Bill, 2026"
    assert not P.named(bill, "Board Governance. The Bill aims to strengthen it.") and P.named(bill, "The Tobacco Board Bill")
    assert P.named("National Commission for Women", "The NCW began in 1992.") and P.named("", "Anything")
    assert not P.named("Thar Desert", "India: an arid region covers 264,091 sq km.")


def test_names_that_the_source_does_not_have():
    text = "The Chinese agency will send a probe to Jupiter."
    assert P.strange_names("China wants to reach Jupiter, the agency of Beijing says.", text) == ["Beijing"]
    assert P.strange_names("The agency of China plans it for March. Later, India may join.", text) == []
    assert P.strange_names("Rates should fall, the Confederation of Indian Industry says.", "CII wants lower rates.") == []
    assert P.strange_names("Now El Nino warms the Pacific Ocean.", "El Niño is a warming of the Pacific.") == []
    assert P.strange_names("Rates should fall, the Chamber of Indian Trade says.", "CII wants lower rates.") == ["Chamber", "Trade"]


def test_the_name_of_a_wikipedia_subject_may_be_said():
    """Until December 2026 it was refused, and stories spoke of 'this organization'."""
    text = "The Commission for Rivers is a statutory body of the state. It was set up in 1992 and has seven members."
    fact = "The Commission for Rivers has existed since 1992; seven members work in it."
    article = Obj(title="Commission for Rivers", evergreen=True, published=None)
    assert G.guard(article, text).ok(fact)
    assert not G.guard(Obj(title="Commission for Rivers", published=None), text).ok(fact)      # a newspaper's headline
    # a term in quotation marks is no quotation
    assert StoryGuard("x", 'The so-called "dark flow" moves galaxies.').ok("Dark flow is a motion of galaxies.")
    assert not StoryGuard("x", 'He said: "Never give up a river."').ok("The slogan is: never give up a river.")


def test_own_words():
    text = ("The commission was established on 28 January 1950 in Rampur. Torrential rain killed at least 17 people there. "
            "The liver is a major metabolic organ exclusively found in vertebrates. Ministers met farmers and promised them "
            "cheaper seeds before the harvest, while traders asked for lower taxes on stored grain and faster trucks.")
    guard = StoryGuard("Rain in Rampur", text)
    for fine in ("It was established on 28 January 1950 in the town of Rampur.", "Rain killed at least 17 people in Rampur.",
                 "The liver is an organ that only vertebrates have."):
        assert guard.ok(fine), fine
    assert "major metabolic organ" in guard.copied("The liver is a major metabolic organ exclusively found in animals.")
    # pieces of several sentences
    assert guard.copied("Ministers promised them cheaper seeds before harvest, traders asked for lower taxes on stored grain, "
                        "farmers met ministers and faster trucks.")
    assert guard.copied("The story is called Rain in Rampur.") == "rain in rampur"
    assert StoryGuard("x", text, free=True).ok("The liver is a major metabolic organ, exclusively found in animals.")
    assert not StoryGuard("x", text, free=True).ok("The liver is a major metabolic organ exclusively found in vertebrates. "
                                                   "Ministers met farmers and promised them cheaper seeds before the harvest.")


def test_the_headline_belongs_to_the_text():
    article = Obj(title="Rampur Bill reaches the house.")
    assert G.with_headline(article, "The Bill has seven parts.") == "Rampur Bill reaches the house. The Bill has seven parts."
    assert G.with_headline(article, " ") == " " and G.with_headline(article, None) is None


def test_the_better_models_read_first(monkeypatch):
    asked = []
    answers = {}
    monkeypatch.setattr(ai, "_refused", {})
    monkeypatch.setattr(ai, "_working", None)

    class Session:
        def post(self, url, **_):
            model = url.split("/models/")[1].split(":")[0]
            asked.append(model)
            ok = answers.get(model, False)
            return Obj(status_code=200 if ok else 503, ok=ok, json=lambda: {
                "candidates": [{"content": {"parts": [{"text": '[{"id": 1}]'}]}}]})

    monkeypatch.setattr(ai, "_ask_reserve", lambda payload, settings, session: session.post(f"/models/{ai.RESERVE}:")
                        if answers.get(ai.RESERVE) else asked.append(ai.RESERVE))
    settings = Obj(gemini_model="gemini-3.5-flash-lite", gemini_api_key="test")
    send = lambda **more: ai.send_payload({"contents": []}, settings, Session(), **more)        # noqa: E731
    answers.update({ai.CAREFUL: True, "gemini-3.5-flash-lite": True})
    send(careful=True), send()
    assert asked == [ai.CAREFUL, "gemini-3.5-flash-lite"]        # and it is not used up by the simple steps
    answers[ai.CAREFUL] = False
    asked.clear()
    for _ in range(3):
        send(careful=True)
    # busy twice in a row: both are left alone
    assert asked == [ai.CAREFUL, ai.RESERVE, "gemini-3.5-flash-lite"] * 2 + ["gemini-3.5-flash-lite"]
    # also when the light models are used up: a silent model would cost 90 seconds each time
    answers.update({"gemini-3.5-flash-lite": False, ai.RESERVE: True})
    asked.clear()
    send()
    assert ai.CAREFUL not in asked and asked[-1] == ai.RESERVE


def test_a_night_with_silent_models_still_ends_in_time(monkeypatch):
    """The job is stopped after 120 minutes. Stories that are ready are published without more questions."""
    class Session:
        def post(self, *_, **__):
            raise AssertionError("asked although it is too late")

    monkeypatch.setattr(ai, "_began", ai.time.monotonic() - ai.RUN_BUDGET - 1)
    monkeypatch.setattr(G.time, "sleep", lambda seconds: pytest.fail("waited although it is too late"))
    settings = Obj(gemini_model="gemini-3.5-flash-lite", gemini_api_key="test")
    assert G.generate(settings, Session(), "prompt", [{"id": 1}]) == {}
    assert ai._first_answer(["gemini-3.5-flash-lite"], {}, settings, Session(), []) is None
    assert ai._ask_reserve({"contents": []}, settings, Session()) is None
    story = {"title": "The Rampur Bill", "fact": "The Bill has seven parts and was passed by the house.", "why_it_matters": None}
    ask = lambda *a: G.generate(settings, Session(), *a)        # noqa: E731
    assert P.compare([story], [source()], ask) == [story]
