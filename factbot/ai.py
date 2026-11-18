"""Turn selected articles into short, original, exam-oriented fact cards.

With GEMINI_API_KEY set, Gemini rewrites each article into a card.
Without a key (or if Gemini fails) a rule-based fallback is used, so the
daily run never ends with an empty day.
"""
from __future__ import annotations

import json
import logging
import re

import requests

from .config import Settings
from .ranker import KEYWORDS, Candidate

log = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Tried in order after settings.gemini_model. Check https://ai.google.dev/gemini-api/docs/models
# once in a while and update this list.
MODEL_FALLBACKS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash"]
GEMINI_TIMEOUT = 90  # seconds per model attempt

# Allowed subject values (Firestore schema)
ALLOWED_SUBJECTS = {"Space", "Physics", "Chemistry", "Biology", "Environment", "Health", "Technology", "Defence"}

# Map AI category strings -> subject
_CATEGORY_TO_SUBJECT: dict[str, str] = {
    "Space": "Space",
    "Defence & Nuclear": "Defence",
    "Biology & Health": "Biology",
    "Environment & Climate": "Environment",
    "Technology & AI": "Technology",
    "Physics & Chemistry": "Physics",
    "General Science": "Biology",
}


def _model_chain(settings: Settings) -> list[str]:
    return [settings.gemini_model] + [m for m in MODEL_FALLBACKS if m != settings.gemini_model]


PROMPT = """You are an editor creating daily "science fact" story cards for Indian \
competitive-exam aspirants (UPSC CSE, SSC, State PSC, Banking, Railways, Defence).

For EACH numbered article below, write one card.

Hard rules:
- Use ONLY information present in the article text. Never invent numbers, dates, names or places.
- Write in your own words. Do not copy sentences from the article.
- Simple English, short sentences, neutral tone.
- If the article is not really about science, technology, space, environment or health, \
set "skip" to true and leave the other fields empty.

Return ONLY a JSON array with one object per article, in the same order, with keys:
  "id": the article number (integer),
  "skip": boolean,
  "title": max 60 characters — a crisp headline,
  "fact": max 150 characters, two short sentences max — the core fact,
  "why_it_matters": max 90 characters — why it matters for a competitive exam (static link, scheme, institution, place),
  "subject": one of ["Space","Physics","Chemistry","Biology","Environment","Health","Technology","Defence"],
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
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:- ")
    cut = re.sub(r"\b(a|an|the|to|in|of|for|on|with|by|at|and|or)\b$", "", cut, flags=re.I).rstrip(",;:- ")
    return cut + "…"


_EXAM_HINTS = {
    "Space": "Space missions come up in Prelims. Note the agency, launch vehicle and objective.",
    "Defence": "Note the system name, the developing body (DRDO, BARC, etc.) and its purpose or range.",
    "Biology": "Note the organisation (ICMR, WHO, IUCN), the disease or species, and any key figures.",
    "Health": "Note the organisation (ICMR, WHO, AIIMS), the drug or disease, and key data.",
    "Environment": "Note the report or convention involved, the year and the key numbers.",
    "Technology": "Note the technology, the Indian mission or scheme linked to it, and its use.",
    "Physics": "Note the discovery, the institution and the scientific principle behind it.",
    "Chemistry": "Note the compound, element or reaction and the institution behind the discovery.",
}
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
        if s and s[-1] in ".!?":
            restored.append(s)
    return restored


def _fallback_text(summary: str, title: str, body: str = "") -> str:
    source_text = summary
    if (summary.endswith("…") or summary.endswith("...")) and body:
        source_text = body

    sents = _complete_sentences(source_text)
    if not sents and body:
        sents = _complete_sentences(body)

    out = ""
    for sent in sents:
        if out and len(out) + 1 + len(sent) > 150:
            break
        out = f"{out} {sent}".strip()
        if len(out) >= 60:
            break

    if not out:
        out = summary.rstrip("…. ").strip() or title
    out = _clip(out, 150)
    if out[-1] not in ".!?…":
        out += "."
    return out


def _category_to_subject(category: str) -> str:
    return _CATEGORY_TO_SUBJECT.get(category, "Biology")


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
    return terms[:4]


def _image_query_for_subject(subject: str) -> str:
    fallback_map = {
        "Space": "galaxy nebula night sky",
        "Physics": "quantum physics energy abstract",
        "Chemistry": "molecules science laboratory",
        "Biology": "dna genetics biology nature",
        "Environment": "nature landscape forest mountains",
        "Health": "medical science dna health",
        "Technology": "futuristic technology circuit computer",
        "Defence": "aerospace defence jet sky",
    }
    return fallback_map.get(subject, "science research")


def fallback_fact(cand: Candidate, body: str = "") -> dict:
    art = cand.article
    subject = _category_to_subject(cand.category)
    return {
        "title": _clip(art.title, 60),
        "fact": _fallback_text(art.summary, art.title, body=body),
        "why_it_matters": _clip(_EXAM_HINTS.get(subject, _DEFAULT_HINT), 90),
        "exam_tags": _key_terms(cand),
        "subject": subject,
        "image_query": _image_query_for_subject(subject),
    }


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
    raw_subject = item.get("subject", "")
    subject = raw_subject if raw_subject in ALLOWED_SUBJECTS else _category_to_subject(cand.category)
    image_query = item.get("image_query") or _image_query_for_subject(subject)
    return {
        "title": _clip(item.get("title") or item.get("headline", ""), 60),
        "fact": _clip(item.get("fact", ""), 150),
        "why_it_matters": _clip(str(item.get("why_it_matters") or item.get("exam_angle") or ""), 90)
            or _clip(_EXAM_HINTS.get(subject, _DEFAULT_HINT), 90),
        "exam_tags": [_clip(str(t), 30) for t in tags if str(t).strip()][:4],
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
            f"[{i}] Source: {cand.article.source}\nTitle: {cand.article.title}\n"
            f"Text: {text[:1800]}"
        )
    payload = {
        "contents": [{"parts": [{"text": PROMPT.format(articles="\n\n".join(blocks))}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
    }
    # Google retires models often. If a model is gone (404) or out of quota (429),
    # quietly try the next one instead of failing the whole day.
    skipped: list[str] = []
    resp = None
    for model in _model_chain(settings):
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
        if resp.status_code in (404, 429):
            skipped.append(f"{model}=HTTP {resp.status_code}")
            log.warning("Gemini model %s unavailable (HTTP %s), trying next", model, resp.status_code)
            continue
        if not resp.ok:  # show Google's reason (bad key, bad request...)
            raise RuntimeError(f"Gemini HTTP {resp.status_code} on {model}: {resp.text[:300]}")
        log.info("Gemini model used: %s", model)
        break
    else:
        raise RuntimeError("No Gemini model worked: " + ", ".join(skipped))
    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("Gemini did not return a JSON array")
    return data


def enrich(
    candidates: list[Candidate],
    bodies: list[str],
    settings: Settings,
    session: requests.Session | None = None,
) -> list[dict | None]:
    """Return one card dict per candidate (None = skip this article)."""
    results: dict[int, dict] = {}
    if settings.gemini_api_key and session is not None:
        try:
            for item in call_gemini(candidates, bodies, settings, session):
                idx = int(item.get("id", 0)) - 1
                if 0 <= idx < len(candidates):
                    results[idx] = item
        except Exception as exc:  # noqa: BLE001
            log.warning("Gemini failed, using rule-based fallback: %s", exc)
            results = {}
    else:
        log.info("No GEMINI_API_KEY set, using rule-based fallback")

    cards: list[dict | None] = []
    for i, cand in enumerate(candidates):
        item = results.get(i)
        if item is not None and item.get("skip"):
            cards.append(None)               # model judged it off-topic
        elif item is not None and _valid(item):
            cards.append(_normalise(item, cand))
        else:
            body = bodies[i] if i < len(bodies) else ""
            cards.append(fallback_fact(cand, body=body))
    return cards
