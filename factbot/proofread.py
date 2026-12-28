"""The last look at a story: does it say what its source says?

A story is written from a list of short facts, so that nobody's sentences are copied. Such a list keeps
every name and number and can still lose who did what. On 28 December 2026 a negative virus test became
a positive one that way, and the health minister who announced it became the patient. Here the model has
the source beside the story. It corrects the story, and only what nobody can correct is taken out."""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import date, datetime, timedelta

from rapidfuzz.fuzz import partial_ratio

from acenews import editor as E
from acenews.fetch import clean

from .config import IST

log = logging.getLogger(__name__)

SIZES = {"title": 60, "fact": 150, "why_it_matters": 90}
SHORTEST = 45                # characters of a fact
STORIES_A_REQUEST = 5
SOURCE = 5000                # characters: as much as the story was written from
ATTEMPTS = 2

STR, INT, YES = {"type": "STRING"}, {"type": "INTEGER"}, {"type": "BOOLEAN"}
SCHEMA = E.schema({"id": INT, "evidence": STR, "problem": STR, "title": STR, "fact": STR, "why_it_matters": STR,
                   "usable": YES})
# The model finds the proof and names the mistake before it writes.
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
an exam, with its names, numbers and dates. Name the subject. Never write 'this organization', 'the region' or
'the Bill' without its name. Give the full date instead of 'on Friday'.
why_it_matters: one more concrete fact from the source, at most {SIZES['why_it_matters']} characters, or an empty string. No advice, no
general remark such as 'policies are evolving'.
Say nothing that the source does not say, and be as careful as the source. Never name patients, victims, suspects
or children. Use your own words: not four or more words in a row as in the source, except names and numbers.
No quotation marks. A story that is right, clear and complete stays word for word as it is.
Answer with: id; evidence: the words of the source that prove the fact, copied exactly, at most 40 words;
problem: what was wrong or missing in the story, at most 12 words, empty if nothing; title; fact; why_it_matters;
usable: false only if the source has no concrete fact for these students."""

RETRY = """
You have answered before, and a program refused the answer for the reason in 'refused'. Repair exactly that."""

NOTHING = {"", "none", "nothing", "no", "n a", "na", "no problem", "no problems", "empty", "ok", "correct", "right"}
_WORDS = {w: n for n, w in enumerate(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split(), 2)}
_WORDS.update({w: 10 * n for n, w in enumerate("thirty forty fifty sixty seventy eighty ninety".split(), 3)})
_NUMBER_WORD = re.compile(r"\b(?:" + "|".join(_WORDS) + r")\b", re.I)
_MONTHS = "January February March April May June July August September October November December".split()


def figures(text: str) -> set[str]:
    """The numbers of a text, however they are written: 6%, six per cent; 2,600, 2600."""
    text = _NUMBER_WORD.sub(lambda m: str(_WORDS[m.group(0).lower()]), text)
    return {n.replace(",", "").rstrip("%") for n in re.findall(r"\d+(?:[.,]\d+)*%?", text)}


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


def strange_names(text: str, source: str) -> list[str]:
    """Names in the middle of a sentence that the source does not have. 'Indian' covers 'India'."""
    known = {w.casefold()[:4] for w in E.words(source)} | {m.casefold()[:4] for m in _MONTHS} | {"indi"}
    names = re.findall(r"(?<![.!?] )(?<!^)\b[A-Z][a-z]{3,}", text)
    return [n for n in names if n.casefold()[:4] not in known]


def copied(text: str, guard: E.Guard) -> str:
    """The words that are too close to the source, or an empty string."""
    if guard.ok(text):
        return ""
    words = E.norm(text).split()
    return next((" ".join(run) for n, store in ((5, guard.bad), (4, guard.four)) for run in E.runs(words, n)
                 if run in store), "a quotation")


def refusal(answer: dict, source: str, guard: E.Guard, day: date | None) -> str:
    """Why this answer cannot be published, in words that help the model. Empty: it can."""
    title, fact = answer["title"], answer["fact"]
    if len(E.words(answer["evidence"])) < 4 or partial_ratio(E.norm(answer["evidence"]), E.norm(source)) < 85:
        return "evidence: these words are not in the source"
    for name, text in (("title", title), ("fact", fact)):
        if not text:
            return f"{name}: empty"
        if len(text) > SIZES[name]:
            return f"{name}: {len(text)} characters, at most {SIZES[name]} are allowed"
        if not E.safe(text):
            return f"{name}: has quotation marks, dots or advice"
        if odd := figures(_without_dates(text, day)) - figures(source):
            return f"{name}: the source does not have the number {', '.join(sorted(odd))}"
        if same := copied(text, guard):
            return f"{name}: say it in other words, the source has the same: {same}"
    if len(fact) < SHORTEST or not E.brief_ok(fact):
        return f"fact: one or two complete sentences of {SHORTEST + 15} to {SIZES['fact']} characters"
    if odd := strange_names(fact, source):
        return f"fact: the source does not name {', '.join(odd)}"
    if " — " in title or not E.headline(title, guard, SIZES["title"]):
        return "title: write a complete headline of 3 to 9 words, unlike the headline of the source"
    return ""


def takeaway(answer: dict, source: str, guard: E.Guard, day: date | None) -> str | None:
    """The second fact of the story. Without a good one there is none."""
    why = answer["why_it_matters"]
    good = (why and len(why) <= SIZES["why_it_matters"] and E.safe(why) and not copied(why, guard)
            and figures(_without_dates(why, day)) <= figures(source) and not strange_names(why, source)
            and not E.repeats(why, [answer["fact"]]))
    return why if good else None


def compare(cards: list[dict | None], sources: list[dict], ask) -> list[dict | None]:
    """The cards after a look at their sources: as they were, corrected, or None.

    sources: {"text", "guard", "published"} for each card. ask(prompt, records, schema) -> {id: answer}."""
    cards = list(cards)
    texts = [clean(s.get("text") or "")[:SOURCE] for s in sources]
    days = [day_of(s.get("published")) for s in sources]
    guards = {i: sources[i]["guard"] for i, c in enumerate(cards) if c and texts[i]}
    open_, refused, wrong, counts = list(guards), {}, {}, Counter()
    if missing := sum(c is not None for c in cards) - len(guards):
        counts["without a source"] = missing
    for attempt in range(ATTEMPTS):
        left = []
        for start in range(0, len(open_), STORIES_A_REQUEST):
            batch = open_[start:start + STORIES_A_REQUEST]
            records = [{"id": i, "published": f"{days[i]:%A, %d %B %Y}" if days[i] else "", "source": texts[i],
                        "story": {k: cards[i].get(k) or "" for k in SIZES}, **refused.get(i, {})} for i in batch]
            answers = ask(PROOFREAD + (RETRY if attempt else ""), records, SCHEMA)
            for i in batch:
                if i not in answers:
                    left.append(i)
                    continue
                answer = {k: answers[i].get(k) for k in SCHEMA["properties"]}
                answer = {k: " ".join(v.split()) if isinstance(v, str) else v if k == "usable" else ""
                          for k, v in answer.items()}
                if answer["usable"] is False:
                    log.info("taken out, nothing to learn: %s | %s", cards[i]["title"], answer["problem"])
                    cards[i] = None
                    counts["taken out"] += 1
                    continue
                if E.norm(answer["problem"]) in NOTHING:
                    answer["problem"] = ""
                if answer["problem"]:
                    wrong[i] = answer["problem"]
                why = refusal(answer, texts[i], guards[i], days[i])
                if why:
                    log.info("sent back: %s | %s | %s", answer["title"], answer["fact"], why)
                    refused[i] = {"answer": {k: answer[k] for k in ("evidence", *SIZES)}, "refused": why}
                    left.append(i)
                    continue
                wrong.pop(i, None)
                new = {k: answer[k] for k in ("title", "fact")}
                new["why_it_matters"] = takeaway(answer, texts[i], guards[i], days[i])
                same = all((cards[i].get(k) or None) == new[k] for k in new)
                counts["right" if same else "corrected"] += 1
                if not same:
                    log.info("corrected: %s | %s | %s -> %s | %s | %s", cards[i]["title"], cards[i]["fact"],
                             answer["problem"] or "clearer", *new.values())
                    cards[i] = {**cards[i], **new, "key_takeaway": new["why_it_matters"]}
                    cards[i].pop("hi", None)          # a translation of the old words
        open_ = left
        if not open_:
            break
    for i in open_:
        if i in wrong:       # known to be wrong, and no good correction came
            log.info("taken out, not corrected: %s | %s | %s", cards[i]["title"], wrong[i], refused[i]["refused"])
            cards[i] = None
            counts["taken out"] += 1
        else:
            counts["not checked"] += 1
            log.warning("not checked: %s | %s", cards[i]["title"], (refused.get(i) or {}).get("refused", "no answer"))
    log.info("proofreading: %s", ", ".join(f"{k} {n}" for k, n in counts.items()) or "nothing to do")
    return cards
