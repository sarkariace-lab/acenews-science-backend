"""Turn selected articles into short, original, exam-oriented fact cards.

With GEMINI_API_KEY set, Gemini rewrites each article into a card.
Without a key (or if Gemini fails) a rule-based fallback is used, so the
daily run never ends with an empty day.
"""
from __future__ import annotations

import json
import logging
import re
import time

import requests

from .config import Settings
from .ranker import KEYWORDS, Candidate
from .sources import is_boilerplate
from .subjects import SUBJECT_BY_NAME, SUBJECT_NAMES, canonical_subject

log = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Tried in order after settings.gemini_model. Check https://ai.google.dev/gemini-api/docs/models
# once in a while and update this list.
MODEL_FALLBACKS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"]
# A better reader, for the comparison of a story with its source and the choice of its clip. It gives
# 20 free answers a day, so the other steps ask it only when the two light models do not answer.
CAREFUL = "gemini-3.8-flash"
CAREFUL_TRIES = 2    # silent or busy so many times in a row: it is left alone for the rest of the run
# The last resort when the free requests of the others are used up. It has a quota of its own, but it
# needs a minute or two for an answer, is often busy, and takes 16,000 tokens of input a minute.
RESERVE = "gemma-4-31b-it"
RESERVE_TOKENS = 15000
RESERVE_TIMEOUT = 300
RESERVE_PAUSES = (0, 3, 5, 10, 15, 30, 30)
RESERVE_BUDGET = 75 * 60     # seconds of one run; then the day is published with what there is
RUN_BUDGET = 95 * 60         # seconds; the job may take 120 minutes, and a day that is ready has to be saved
GEMINI_TIMEOUT = 90  # seconds per model attempt
GEMINI_BATCH = 9     # articles per Gemini request (a full day is ~30 articles -> several requests)
GEMINI_PAUSE = 2.0   # seconds between batches, keeps free-tier rate limits happy

# Allowed subject values (Firestore schema): one story ring per subject in the app
ALLOWED_SUBJECTS = set(SUBJECT_NAMES)

# Card size limits (the app's card layout) and the minimum for a card to be worth reading.
TITLE_MAX, FACT_MAX, WHY_MAX = 60, 150, 90
TITLE_MIN, FACT_MIN = 3, 30


_working: str | None = None  # the model that answered last; asked first next time


def _model_chain(settings: Settings) -> list[str]:
    chain = [settings.gemini_model] + [m for m in MODEL_FALLBACKS if m != settings.gemini_model]
    if _working in chain:
        chain.remove(_working)
        chain.insert(0, _working)
    return chain


PROMPT = """You are an editor creating daily fact story cards for Indian \
competitive-exam aspirants (UPSC CSE, SSC, State PSC, Banking, Railways, Defence).
Subjects covered: Polity, History, Geography, Economy, Environment, Biology, Science, \
Space, Technology, Defence.

The reader sees ONLY your card and never opens the link. So every card must teach ONE complete, \
concrete, self-contained fact that is useful for exams or general knowledge.

For EACH numbered article below, write one card.

Hard rules:
- Use ONLY information present in the article text. Never invent numbers, dates, names or places.
- "fact" = one or two COMPLETE sentences stating the actual knowledge: who or what, where, when, \
how much. Name the subject explicitly. Never start with It, This, These, They, He or She.
- No teasers and no vague claims ("scientists found surprising evidence", "a new study shows", \
"experts say"). Say WHAT was found or decided. If the text has no concrete fact, set "skip" to true.
- Never end with "..." or "…". Every sentence must be finished and make sense on its own.
- Write in your own words. Do not copy sentences from the article. Simple English, neutral tone.
- "Source: Wikipedia" items are reference entries, not news. State the single most exam-worthy \
fact in them (a definition, year, Article number, place, person, institution or number).
- Keep the "Subject hint" as the subject unless it is clearly wrong.
- Set "skip" to true (other fields empty) if the text is only a login, paywall or cookie message, \
is not about one of the subjects above, or is a niche local result with no general-knowledge value.

Style example (do not reuse): "The Finance Commission, set up under Article 280, recommends how \
tax revenue is shared between the Centre and the States."

Return ONLY a JSON array with one object per article, in the same order, with keys:
  "id": the article number (integer),
  "skip": boolean,
  "title": max 60 characters — a complete headline, never cut off,
  "fact": 50 to 150 characters, two short sentences max — the complete core fact,
  "why_it_matters": max 90 characters — why it matters for a competitive exam (static link, scheme, institution, place),
  "subject": one of ["Polity","History","Geography","Economy","Environment","Biology","Science","Space","Technology","Defence"],
  "exam_tags": array of 2-4 short terms worth remembering for exams,
  "image_query": a 2-3 keyword string suitable for a Pexels image search (e.g. "quantum physics lab")

ARTICLES:
{articles}
"""


_ABBREVIATIONS = (
    ("U.S.", "U_S_"),
    ("Dr.", "Dr_"),
    ("Prof.", "Prof_"),
    ("e.g.", "e_g_"),
    ("i.e.", "i_e_"),
    ("vs.", "vs_"),
    ("Jan.", "Jan_"),
    ("Feb.", "Feb_"),
    ("Nov.", "Nov_"),
    ("Dec.", "Dec_"),
    ("No.", "No_"),
)


def _clip(text: str, limit: int) -> str:
    """Short labels (tags): cut at a word boundary and mark the cut with an ellipsis."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:- ")
    cut = re.sub(r"\b(a|an|the|to|in|of|for|on|with|by|at|and|or)\b$", "", cut, flags=re.I).rstrip(",;:- ")
    return cut + "…"


def _clip_words(text: str, limit: int) -> str:
    """Headlines: cut at a word boundary, no ellipsis, never end on a dangling word."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit + 1].rsplit(" ", 1)[0].rstrip(",;:- ")
    return re.sub(r"\b(a|an|the|to|in|of|for|on|with|by|at|and|or)\b$", "", cut, flags=re.I).rstrip(",;:- ")


TAG_MAX = 40


def _tag_ok(tag: str) -> bool:
    """Tags are labels: whole or not at all (a clipped 'Scheduled Castes…' is worse than none)."""
    return bool(tag) and len(tag) <= TAG_MAX and "…" not in tag and "..." not in tag


_PRONOUN_START = re.compile(r"^(it|this|these|those|they|he|she|his|her|its|their|such|also|however|but|and|so)\b", re.I)
_PARENS = re.compile(r"\s*\([^)]*\)")


def _ends_sentence(text: str) -> bool:
    return text.rstrip("\"'”’) ").endswith((".", "!", "?"))


def _bad_text(text: str) -> bool:
    """Empty, cut off with an ellipsis, or page chrome (paywall/login/cookie text)."""
    t = (text or "").strip()
    return (not t) or "…" in t or "..." in t or is_boilerplate(t)


def card_ok(card: dict | None) -> bool:
    """Quality gate: a card is published only if a reader learns a complete fact from it alone."""
    if not card:
        return False
    title = str(card.get("title") or "").strip()
    fact = str(card.get("fact") or "").strip()
    why = str(card.get("why_it_matters") or "").strip()
    if _bad_text(title) or _bad_text(fact) or _bad_text(why):
        return False
    if not (TITLE_MIN <= len(title) <= TITLE_MAX):
        return False
    if not (FACT_MIN <= len(fact) <= FACT_MAX) or not _ends_sentence(fact):
        return False
    return len(why) <= WHY_MAX


def _fit_sentences(text: str, limit: int) -> str:
    """Whole sentences of `text` that fit into `limit` chars ('' if not even the first one fits)."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    out = ""
    for sent in _complete_sentences(text):
        if len(f"{out} {sent}".strip()) > limit:
            break
        out = f"{out} {sent}".strip()
    return out


_EXAM_HINTS = {name: subj.hint for name, subj in SUBJECT_BY_NAME.items()}
_DEFAULT_HINT = "Note the names, places and numbers in this news."

_ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9\-]{2,}\b")
_NOT_TERMS = {"THE", "AND", "FOR", "NEW", "HOW", "WHY", "ALL", "NOT", "ARE", "WAS", "CAN"}


def _complete_sentences(text: str) -> list[str]:
    """Extract complete sentences without splitting on abbreviations."""
    cleaned = text.replace("...", " ").replace("…", " ")
    for abbr, placeholder in _ABBREVIATIONS:
        cleaned = cleaned.replace(abbr, placeholder)
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    restored = []
    for s in sents:
        for abbr, placeholder in _ABBREVIATIONS:
            s = s.replace(placeholder, abbr)
        if s and _ends_sentence(s):
            restored.append(s)
    return restored


_WS = re.compile(r"\s+")

# Where a long sentence may be ended early: a comma, or the start of a trailing clause.
_CLAUSE_BREAK = re.compile(
    r",\s+|\s+(?=(?:during|while|when|where|which|who|whose|after|before|because|since|although|"
    r"including|using|under|to)\s)"
)
_HAS_VERB = re.compile(
    r"\b(is|are|was|were|has|have|had|can|could|will|would|refers?|means?|consists?|comprises?|"
    r"includes?|contains?|forms?|lies|located|known|called|named|[a-z]{3,}ed)\b", re.I)
_DANGLING = {"a", "an", "the", "of", "in", "on", "at", "and", "or", "by", "with", "for", "as", "to",
             "is", "was", "are", "were", "that", "than", "from", "into", "its", "their", "his", "her"}


def _compress(sentence: str, limit: int = FACT_MAX) -> str | None:
    """Shorten an over-long sentence by ending it at the last clause that fits.

    "A was B at X, in Y, during Z." -> "A was B at X, in Y."  The result is still a complete
    statement (needs a verb, no dangling word, balanced brackets); otherwise None.
    """
    body = sentence.rstrip(".!? ")
    best = None
    for m in _CLAUSE_BREAK.finditer(body):
        prefix = body[: m.start()].rstrip(",;:- ")
        if len(prefix) + 1 > limit:
            break
        words = prefix.split()
        if (len(prefix) >= 60 and words and words[-1].lower() not in _DANGLING
                and prefix.count("(") == prefix.count(")") and _HAS_VERB.search(prefix)):
            best = prefix
    return best + "." if best else None


def _fit(sentence: str, limit: int = FACT_MAX) -> str | None:
    """The sentence if it fits; else without (brackets); else ended at an earlier clause; else None."""
    if len(sentence) <= limit:
        return sentence
    short = _WS.sub(" ", _PARENS.sub("", sentence)).strip()
    if len(short) <= limit:
        return short
    return _compress(short, limit)


_TITLE_TAIL = {"a", "an", "the", "to", "in", "of", "for", "on", "with", "by", "at", "and", "or", "as",
               "even", "but", "amid", "after", "while", "over", "from", "that", "than", "is", "are", "was"}


def _clean_title(title: str) -> str:
    """RSS titles are often cut with an ellipsis ('... even as…'): drop it and any dangling words."""
    title = (title or "").strip()
    if not title.endswith(("…", "...")):
        return title
    words = title.rstrip("….").rstrip().rstrip(",;:- ").split()
    while words and words[-1].lower() in _TITLE_TAIL:
        words.pop()
    return " ".join(words)


def _pick_sentences(text: str) -> str:
    """Complete sentences from `text` that fit a card, or '' when none does."""
    if not text:
        return ""
    sents = [s for s in _complete_sentences(text) if not is_boilerplate(s)]
    fitted = [_fit(s) for s in sents]
    start = next((i for i, f in enumerate(fitted) if f and not _PRONOUN_START.match(f)), None)
    if start is None:   # only pronoun-led sentences left: better than nothing
        start = next((i for i, f in enumerate(fitted) if f), None)
    if start is not None:
        out = fitted[start] or ""
        for nxt in fitted[start + 1:]:
            if len(out) >= 60 or nxt is None or len(out) + 1 + len(nxt) > FACT_MAX:
                break
            out = f"{out} {nxt}"
        return out if len(out) >= FACT_MIN else ""
    # No complete sentence: accept an untruncated fragment that only lacks its final full stop
    # (some feeds omit it), but never anything that was cut off.
    frag = text.strip()
    if frag and not _bad_text(frag) and not _ends_sentence(frag) and FACT_MIN <= len(frag) < FACT_MAX:
        return frag + "."
    return ""


def _fallback_text(summary: str, title: str, body: str = "") -> str:
    """Rule-based fact: complete sentences only. '' means 'nothing good enough'."""
    truncated = summary.endswith(("…", "..."))
    order = [body, summary] if (truncated or not summary) and body else [summary, body]
    for text in order:
        out = _pick_sentences(text)
        if out:
            return out
    return ""


def _category_to_subject(category: str) -> str:
    return canonical_subject(category, default="Science")


def _key_terms(cand: Candidate) -> list[str]:
    text = f"{cand.article.title}. {cand.article.summary}"
    terms: list[str] = []

    def have(t: str) -> bool:
        return t.lower() in {x.lower() for x in terms}

    for acro in _ACRONYM_RE.findall(text):
        if acro not in _NOT_TERMS and not have(acro):
            terms.append(acro)
    low = text.lower()
    words = KEYWORDS.get(cand.category, {})
    for kw, _weight in sorted(words.items(), key=lambda kv: -kv[1]):
        kw = kw.strip()
        if len(kw) >= 3 and not have(kw) and re.search(r"\b" + re.escape(kw) + r"\b", low):
            terms.append(kw.title())
    return [t for t in terms if _tag_ok(t)][:4]


def _image_query_for_subject(subject: str) -> str:
    subj = SUBJECT_BY_NAME.get(subject)
    return subj.image_queries[0] if subj else "science research"


def fallback_fact(cand: Candidate, body: str = "") -> dict | None:
    """Rule-based card (used when the AI is unavailable). None if it cannot be made good enough."""
    art = cand.article
    fact = _fallback_text(art.summary, art.title, body=body)
    if not fact:
        return None
    subject = _category_to_subject(cand.category)
    tags = _key_terms(cand)
    if len(tags) < 2 and art.evergreen:      # no acronyms/keywords found: the topic itself is the tag
        tags = [t for t in (art.title.strip(), subject) if _tag_ok(t) and t not in tags] + tags
    card = {
        "title": _clip_words(_clean_title(art.title), TITLE_MAX),
        "fact": fact,
        "why_it_matters": _clip(_EXAM_HINTS.get(subject, _DEFAULT_HINT), WHY_MAX),
        "exam_tags": tags[:4],
        "subject": subject,
        "image_query": _image_query_for_subject(subject),
    }
    return card if card_ok(card) else None


def _valid(item: dict) -> bool:
    return (
        isinstance(item, dict)
        and not item.get("skip")
        and isinstance(item.get("title"), str) and item["title"].strip()
        and isinstance(item.get("fact"), str) and len(item["fact"].strip()) >= 10
    )


def _normalise(item: dict, cand: Candidate) -> dict:
    tags = item.get("exam_tags") or []
    if not isinstance(tags, list):
        tags = []
    if cand.article.evergreen:
        subject = cand.category   # evergreen topics belong to the subject they were picked for
    else:
        subject = canonical_subject(item.get("subject")) or _category_to_subject(cand.category)
    image_query = item.get("image_query") or _image_query_for_subject(subject)
    why = _fit_sentences(str(item.get("why_it_matters") or item.get("exam_angle") or ""), WHY_MAX)
    return {
        "title": _clip_words(item.get("title") or item.get("headline", ""), TITLE_MAX),
        "fact": _fit_sentences(item.get("fact", ""), FACT_MAX),     # whole sentences only, never cut mid-way
        "why_it_matters": why or _clip(_EXAM_HINTS.get(subject, _DEFAULT_HINT), WHY_MAX),
        "exam_tags": [t for t in (str(x).strip() for x in tags) if _tag_ok(t)][:4],
        "subject": subject,
        "image_query": str(image_query)[:100],
    }


def call_gemini(
    candidates: list[Candidate],
    bodies: list[str],
    settings: Settings,
    session: requests.Session,
) -> list[dict]:
    blocks = []
    for i, (cand, body) in enumerate(zip(candidates, bodies), start=1):
        text = body or cand.article.summary
        blocks.append(
            f"[{i}] Source: {cand.article.source}\nSubject hint: {cand.category}\n"
            f"Title: {cand.article.title}\nText: {text[:1800]}"
        )
    payload = {
        "contents": [{"parts": [{"text": PROMPT.format(articles="\n\n".join(blocks))}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
    }
    return send_payload(payload,settings,session)


_KEY = re.compile(r"AIza[\w-]+|AQ\.[\w.-]+|api_key:\S+")


def refusal(resp) -> str:
    """Google's own words for a refused request, without the key that some of them quote.
    The logs of this repository are public."""
    try:
        error = resp.json()["error"]
        text = f"{error.get('status', '')}: {error.get('message', '')}"
    except (ValueError, KeyError, TypeError, AttributeError):
        return "no reason given"
    return _KEY.sub("<key>", " ".join(text.split()))[:220]


_began = time.monotonic()                  # of this run


def _late() -> bool:
    """Too late for another question: what has no answer yet stays as it is, and the day is published."""
    return time.monotonic() - _began > RUN_BUDGET


_minute: list[tuple[float, int]] = []     # when the reserve model read how many tokens
_spent = 0.0                               # seconds that it has taken in this run


def _tokens(payload) -> int:
    """About how many tokens a request has: a picture counts 280, text a quarter of its letters."""
    parts = [p for c in payload.get("contents") or [] for p in c.get("parts") or []]
    pictures = sum("inline_data" in p for p in parts)
    return 280 * pictures + sum(len(p.get("text", "")) for p in parts) // 4 + 300


def _ask_reserve(payload, settings, session):
    """The answer of the reserve model, or None."""
    global _spent
    start = time.monotonic()
    try:
        return _reserve_tries(payload, settings, session, start)
    finally:
        _spent += time.monotonic() - start


def _reserve_tries(payload, settings, session, start):
    need = _tokens(payload)
    if need > RESERVE_TOKENS:
        return None
    config = dict(payload.get("generationConfig") or {}, thinkingConfig={"thinkingLevel": "minimal"},
                  maxOutputTokens=16384)
    config.pop("mediaResolution", None)       # a setting of the Gemini models
    for pause in RESERVE_PAUSES:
        if _late() or _spent + time.monotonic() - start > RESERVE_BUDGET:
            log.warning("No time left for the reserve model")
            return None
        now = time.monotonic()
        _minute[:] = [(when, n) for when, n in _minute if when > now - 61]
        full = sum(n for _, n in _minute) + need > RESERVE_TOKENS
        time.sleep(max(pause, _minute[-1][0] + 61 - now if full and _minute else 0))
        began = time.monotonic()
        try:
            resp = session.post(GEMINI_URL.format(model=RESERVE), timeout=RESERVE_TIMEOUT, json={
                **payload, "generationConfig": config},
                headers={"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"})
        except requests.exceptions.Timeout:
            log.warning("Reserve model timed out after %ss", RESERVE_TIMEOUT)
            continue
        if resp.status_code != 503:           # a busy model has read nothing
            _minute.append((began, need))
        if resp.ok:
            log.info("Gemini model used: %s (reserve), %.0fs", RESERVE, time.monotonic() - began)
            return resp
        log.warning("Reserve model unavailable (HTTP %s)", resp.status_code)
        if resp.status_code not in (429, 500, 502, 503, 504):
            return None
    return None


problem = ""      # Google's reason for the last refusal; main.py shows it on the page of the run


_refused: dict[str, int] = {}      # how often in a row the better models have not answered


def send_payload(payload, settings, session, careful=False):
    """The answer of the first model that gives one. careful: a task that needs a good reader."""
    if _late():
        raise RuntimeError("no time left in this run")
    skipped: list[str] = []
    resp = None
    if careful:
        resp = _first_answer([CAREFUL], payload, settings, session, skipped)
        if resp is None and _refused.get(RESERVE, 0) < CAREFUL_TRIES:
            resp = _ask_reserve(payload, settings, session)
            _refused[RESERVE] = 0 if resp is not None else _refused.get(RESERVE, 0) + 1
    if resp is None:
        resp = _first_answer(_model_chain(settings), payload, settings, session, skipped)
    if resp is None:
        resp = _ask_reserve(payload, settings, session)
    if resp is None:
        raise RuntimeError("No Gemini model worked: " + ", ".join(skipped))
    parts = resp.json()["candidates"][0]["content"]["parts"]
    data = json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))
    if not isinstance(data, list):
        raise ValueError("Gemini did not return a JSON array")
    return data


def _first_answer(models, payload, settings, session, skipped):
    global _working, problem
    # Google retires models often. If a model is gone (404) or out of quota (429),
    # quietly try the next one instead of failing the whole day.
    for model in models:
        if _late():
            break
        # A silent model costs 90 seconds, and at the end of a day every request comes to this one.
        if model == CAREFUL:
            if _refused.get(model, 0) >= CAREFUL_TRIES:
                continue
            _refused[model] = _refused.get(model, 0) + 1
        try:
            resp = session.post(
                GEMINI_URL.format(model=model),
                headers={"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=GEMINI_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            skipped.append(f"{model}=timeout")
            log.warning("Gemini model %s timed out after %ss, trying next", model, GEMINI_TIMEOUT)
            continue
        if resp.status_code in (404, 429, 500, 502, 503, 504):
            skipped.append(f"{model}=HTTP {resp.status_code}")
            log.warning("Gemini model %s unavailable (HTTP %s), trying next", model, resp.status_code)
            continue
        if not resp.ok:  # show Google's reason (bad key, bad request...)
            problem = refusal(resp)
            raise RuntimeError(f"Gemini HTTP {resp.status_code} on {model}: {problem}")
        log.info("Gemini model used: %s", model)
        if model == CAREFUL:
            _refused[model] = 0
        else:
            _working = model
        return resp
    return None


def enrich(
    candidates: list[Candidate],
    bodies: list[str],
    settings: Settings,
    session: requests.Session | None = None,
) -> list[dict | None]:
    """Return one card dict per candidate (None = skip this article)."""
    results: dict[int, dict] = {}
    if settings.gemini_api_key and session is not None:
        # A full day has ~30 articles: ask Gemini in batches. A failed batch only
        # affects its own articles, which get rule-based cards instead.
        for start in range(0, len(candidates), GEMINI_BATCH):
            chunk = candidates[start:start + GEMINI_BATCH]
            chunk_bodies = bodies[start:start + GEMINI_BATCH]
            if start and GEMINI_PAUSE:
                time.sleep(GEMINI_PAUSE)
            try:
                for item in call_gemini(chunk, chunk_bodies, settings, session):
                    idx = int(item.get("id", 0)) - 1
                    if 0 <= idx < len(chunk):
                        results[start + idx] = item
            except Exception as exc:  # noqa: BLE001
                log.warning("Gemini failed for articles %d-%d, using rule-based fallback: %s",
                            start + 1, start + len(chunk), exc)
    else:
        log.info("No GEMINI_API_KEY set, using rule-based fallback")

    cards: list[dict | None] = []
    dropped = 0
    for i, cand in enumerate(candidates):
        item = results.get(i)
        if item is not None and item.get("skip"):
            cards.append(None)               # model judged it off-topic / no concrete fact
            continue
        card = _normalise(item, cand) if (item is not None and _valid(item)) else None
        if not card_ok(card):                # AI card missing or not a complete fact -> rule-based
            body = bodies[i] if i < len(bodies) else ""
            card = fallback_fact(cand, body=body)
            if card is None:
                dropped += 1
                log.info("dropped %r: no complete, self-contained fact could be made", cand.article.title[:70])
        cards.append(card)                   # None = skipped, a spare candidate takes its place
    if dropped:
        log.info("%d of %d candidates dropped by the quality check", dropped, len(candidates))
    return cards
