"""The last look at a story: does it say what its source says?

A story is written from a list of short facts, so that nobody's sentences are copied. Such a list keeps
every name and number and can still lose who did what. On 28 December 2026 a negative virus test became
a positive one that way, and the health minister who announced it became the patient. Here the model has
the source beside the story. It corrects the story, and only what nobody can correct is taken out."""
from __future__ import annotations

import logging
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta

from acenews import editor as E
from acenews.fetch import clean

from .config import IST
from .wording import MONTHS, SMALL, StoryGuard

log = logging.getLogger(__name__)

SIZES = {"title": 60, "fact": 150, "why_it_matters": 90}
SHORTEST = 45                # characters of a fact
STORIES_A_REQUEST = 5
SOURCE = 5000                # characters: as much as the story was written from
ATTEMPTS = 3                 # the last one goes to the better models, which are slow

STR, INT, YES = {"type": "STRING"}, {"type": "INTEGER"}, {"type": "BOOLEAN"}
SCHEMA = E.schema({"id": INT, "subject": STR, "evidence": STR, "problem": STR, "title": STR, "fact": STR,
                   "why_it_matters": STR, "usable": YES})
# The model names the subject, finds the proof and the mistake before it writes.
SCHEMA["propertyOrdering"] = list(SCHEMA["properties"])

PROOFREAD = f"""You are the last editor of short fact stories for Indian students of competitive exams. Each record
has a source text, the day it was published (empty for an encyclopedia) and a story: title, fact, why_it_matters.
The story was written from loose notes by somebody who did not see the source, so it may mix things up.
Compare every statement with the source:
- Who did it, said it or suffered it? To whom do a name, an office and a number belong?
- Yes or no, positive or negative, approved or only planned, proved or only claimed, may or will?
- All or a part, how many of what, which unit, which place, which date?
Then return the story, right and clear for somebody who knows nothing about it:
title: a complete headline of 3 to 9 words, at most {SIZES['title']} characters, that names the subject: the law,
body, place, person, mission or thing. No label such as 'India — arid region'.
fact: one or two complete sentences, {SHORTEST + 15} to {SIZES['fact']} characters in all: the fact of the source that is most useful for
an exam, with its names, numbers and dates. Say the name of the subject: not 'the Bill', but 'the Tobacco Board
(Amendment) Bill', never 'this organization' or 'the region'. Give the full date instead of 'on Friday'.
why_it_matters: one more concrete fact from the source, at most {SIZES['why_it_matters']} characters, or an empty string. No advice, no
general remark such as 'policies are evolving'.
Say nothing that the source does not say, and be as careful as the source. Never name patients, victims, suspects
or children. Build your own sentence: not seven words in a row as in the source, and another title than the source.
Write plain English with short, common words; many readers learn English as their second language.
No quotation marks. A story that is right, clear and complete stays word for word as it is.
Answer with: id; subject: the full name of what the story is about, as the source writes it, for example
'Tobacco Board (Amendment) Bill, 2026' or 'Thar Desert'; evidence: the words of the source that prove the fact,
copied exactly, at most 40 words;
problem: what was wrong or missing in the story, at most 12 words, empty if nothing; title; fact; why_it_matters;
usable: false only if the source has no concrete fact for these students."""

RETRY = """
You have answered before, and a program refused the answer for the reason in 'refused'. Repair exactly that."""

NOTHING = {"", "none", "nothing", "no", "n a", "na", "no problem", "no problems", "empty", "ok", "correct", "right"}
_WORDS = {w: n for n, w in enumerate(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split(), 2)}            # "one" is mostly no number
_PARTS = {"half": "50", "third": "33", "two-thirds": "67", "quarter": "25", "three-quarters": "75",
          "three-fourths": "75", "fifth": "20", "tenth": "10"}
# Words with a capital letter that say what a name is: the Pacific Ocean, the Union Government.
KINDS = {w[:4] for w in "india ocean river desert island state district union government ministry earth moon".split()}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORDS.update(_TENS)
_WORDS.update({f"{t}-{w}": n + m for t, n in _TENS.items()
               for m, w in enumerate("one two three four five six seven eight nine".split(), 1)})
_WORDS.update({w + end: n for w, n in (("third", 3), ("fourth", 4), ("quarter", 4), ("fifth", 5), ("tenth", 10))
               for end in ("", "s")})
_NUMBER_WORD = re.compile(r"\b(?:" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")\b", re.I)


def figures(text: str) -> set[str]:
    """The numbers of a text, however they are written: 6%, six per cent; 2,600, 2600; three-fourths."""
    text = _NUMBER_WORD.sub(lambda m: str(_WORDS[m.group(0).lower()]), text)
    return {n.replace(",", "").rstrip("%") for n in re.findall(r"\d+(?:[.,]\d+)*%?", text)}


def shares(text: str) -> set[str]:
    """'Over half' may become 'over 50 per cent'."""
    text = text.casefold().replace("two thirds", "two-thirds")
    return {n for part, n in _PARTS.items() if re.search(rf"\b{part}s?\b", text)}


def day_of(published) -> date | None:
    if isinstance(published, str):
        try:
            published = datetime.fromisoformat(published)
        except ValueError:
            return None
    if isinstance(published, datetime):
        return (published.astimezone(IST) if published.tzinfo else published).date()
    return published


def _without_dates(text: str, day: date | None) -> str:
    """Leaves out the dates that a reader can work out: the source says 'on Friday' or 'November 20'."""
    if not day:
        return text
    for n in range(-10, 11):
        d = day + timedelta(days=n)
        text = re.sub(rf"\b{d.day} {d:%B}\b|\b{d:%B} {d.day}\b", " ", text)
    return re.sub(rf"\b(?:{day.year - 1}|{day.year}|{day.year + 1})\b", " ", text)


def _plain(text: str) -> str:
    """'El Niño' and 'El Nino' are one name."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def strange_names(text: str, source: str) -> list[str]:
    """Names in the middle of a sentence that the source does not have. 'Indian' covers 'India',
    'CII' covers 'Confederation of Indian Industry', and 'the Pacific' may become 'the Pacific Ocean'."""
    text = _plain(text)
    words = {w.casefold() for w in E.words(_plain(source))}
    known = {w[:4] for w in words} | {m[:4] for m in MONTHS} | KINDS
    for name in re.findall(r"\b[A-Z][a-z]+(?:(?: (?:of|for|and|the|on))* [A-Z][a-z]+)+", text):
        parts = re.findall(r"[A-Z][a-z]+", name)
        if "".join(p[0] for p in parts).casefold() in words:
            known |= {p.casefold()[:4] for p in parts}
    return [n for n in re.findall(r"(?<![.!?] )(?<!^)\b[A-Z][a-z]{3,}", text) if n.casefold()[:4] not in known]


def quoted(evidence: str, source: str) -> bool:
    """Are these words of the source? The model may leave something out between two pieces."""
    runs, known = list(E.runs(E.norm(evidence).split(), 3)), set(E.runs(E.norm(source).split(), 3))
    return len(runs) > 1 and sum(r in known for r in runs) >= 0.6 * len(runs)


def named(subject: str, text: str) -> bool:
    """Does the reader learn what the story is about? Most words of the name, or its short form."""
    names = [w for w in E.words(subject) if len(w) > 2 and w.casefold() not in SMALL and not w.isdigit()]
    words = {w.casefold()[:4] for w in E.words(text)}
    short = "".join(w[0] for w in names).casefold()
    return (not names or 2 * sum(w.casefold()[:4] in words for w in names) > len(names)
            or len(short) > 1 and short in E.norm(text).split())


def refusal(answer: dict, source: str, guard: StoryGuard, day: date | None) -> str:
    """Why this answer cannot be published, in words that help the model. Empty: it can."""
    title, fact = answer["title"], answer["fact"]
    if not quoted(answer["evidence"], source):
        return "evidence: these words are not in the source"
    for name, text in (("title", title), ("fact", fact)):
        if not text:
            return f"{name}: empty"
        if len(text) > SIZES[name]:
            return f"{name}: {len(text)} characters, at most {SIZES[name]} are allowed"
        if not E.safe(text):
            return f"{name}: has quotation marks, dots or advice"
        if odd := figures(_without_dates(text, day)) - figures(source) - shares(source):
            return f"{name}: the source does not have the number {', '.join(sorted(odd))}"
        if same := guard.copied(text):
            return f"{name}: say it in other words, the source has the same: {same}"
    if len(fact) < SHORTEST or not E.brief_ok(fact):
        return f"fact: one or two complete sentences of {SHORTEST + 15} to {SIZES['fact']} characters"
    if odd := strange_names(fact, source):
        return f"fact: the source does not name {', '.join(odd)}"
    if not named(answer["subject"], f"{title} {fact}"):
        return f"the reader does not learn what the story is about, name it: {answer['subject']}"
    if " — " in title or len(E.words(title)) < 3:
        return "title: write a complete headline of 3 to 9 words"
    if not E.headline(title, guard, SIZES["title"]):
        return "title: too much like the headline of the source, or not complete; use other words in another order"
    return ""


def takeaway(answer: dict, source: str, guard: StoryGuard, day: date | None) -> str | None:
    """The second fact of the story. Without a good one there is none."""
    why = answer["why_it_matters"]
    if why and (len(why) > SIZES["why_it_matters"] or not E.safe(why) or guard.copied(why)
                or figures(_without_dates(why, day)) - figures(source) - shares(source) or strange_names(why, source)
                or E.repeats(why, [answer["fact"]])):
        log.info("second fact left out: %s", why)
        return None
    return why or None


def _tidy(answer: dict) -> dict:
    """The answer with all its fields as text, and an empty 'problem' when the model wrote 'none'."""
    tidy = {k: " ".join(v.split()) if isinstance(v := answer.get(k), str) else ""
            for k in ("subject", "evidence", "problem", *SIZES)}
    if E.norm(tidy["problem"]) in NOTHING:
        tidy["problem"] = ""
    return {**tidy, "usable": answer.get("usable") is not False}


def _corrected(card: dict, answer: dict, why: str | None) -> dict:
    """The card with the texts of the answer; the same card if nothing has changed."""
    new = {"title": answer["title"], "fact": answer["fact"], "why_it_matters": why}
    if all((card.get(k) or None) == v for k, v in new.items()):
        return card
    log.info("corrected: %s | %s | %s -> %s | %s | %s", card["title"], card["fact"], answer["problem"] or "clearer",
             *new.values())
    card = {**card, **new, "key_takeaway": why}
    card.pop("hi", None)                 # a translation of the old words
    return card


def compare(cards: list[dict | None], sources: list[dict], ask, ask_better=None) -> list[dict | None]:
    """The cards after a look at their sources: as they were, corrected, or None.

    sources: {"text", "guard", "published"} for each card. ask(prompt, records, schema) -> {id: answer};
    ask_better goes to slower models that read better, for what the others could not settle."""
    cards = list(cards)
    texts = [clean(s.get("text") or "")[:SOURCE] for s in sources]
    days = [day_of(s.get("published")) for s in sources]
    waiting = [i for i, card in enumerate(cards) if card and texts[i]]
    counts = Counter({"without a source": sum(c is not None for c in cards) - len(waiting)})
    refused: dict[int, dict] = {}        # the last answer that did not hold, and why
    wrong: dict[int, str] = {}           # what the model found wrong in a story that is not corrected yet

    def record(i):
        return {"id": i, "published": f"{days[i]:%A, %d %B %Y}" if days[i] else "", "source": texts[i],
                "story": {k: cards[i].get(k) or "" for k in SIZES}, **refused.get(i, {})}

    def settled(i, answer) -> bool:
        if not answer["usable"]:
            log.info("taken out, nothing to learn: %s | %s", cards[i]["title"], answer["problem"])
            cards[i] = None
            counts["taken out"] += 1
            return True
        if answer["problem"]:
            wrong[i] = answer["problem"]
        guard = sources[i]["guard"]
        if why := refusal(answer, texts[i], guard, days[i]):
            log.info("sent back: %s | %s | %s", answer["title"], answer["fact"], why)
            refused[i] = {"answer": {k: answer[k] for k in ("evidence", *SIZES)}, "refused": why}
            return False
        old = cards[i]
        cards[i] = _corrected(old, answer, takeaway(answer, texts[i], guard, days[i]))
        counts["right" if cards[i] is old else "corrected"] += 1
        return True

    for attempt in range(ATTEMPTS):
        ask = (ask_better or ask) if attempt == ATTEMPTS - 1 else ask
        left = []
        for start in range(0, len(waiting), STORIES_A_REQUEST):
            batch = waiting[start:start + STORIES_A_REQUEST]
            answers = ask(PROOFREAD + (RETRY if attempt else ""), [record(i) for i in batch], SCHEMA)
            left += [i for i in batch if i not in answers or not settled(i, _tidy(answers[i]))]
        waiting = left
    for i in waiting:
        if i in wrong:                   # and no good correction came
            log.info("taken out, not corrected: %s | %s | %s", cards[i]["title"], wrong[i], refused[i]["refused"])
            cards[i] = None
            counts["taken out"] += 1
        else:
            counts["not checked"] += 1
            log.warning("not checked: %s | %s", cards[i]["title"], refused.get(i, {}).get("refused", "no answer"))
    log.info("proofreading: %s", ", ".join(f"{k} {n}" for k, n in counts.items() if n) or "nothing to do")
    return cards
