"""Evergreen (static) topics for subjects that news feeds cover poorly.

Polity, History and Geography almost never have fresh RSS items every day, so each
subject has a hand-picked topic bank in topics.json (Wikipedia article titles).
Every night we take the next unused topics, download the Wikipedia lead summary and
hand it to the same AI step as news articles. "On this day" events with an Indian
angle are added to History.

Wikipedia text is CC BY-SA: cards keep source_name="Wikipedia" and source_url so
the credit is always visible. Any network problem returns fewer topics, never a crash.
"""
from __future__ import annotations

import json
import logging
import random
import re
from datetime import date
from pathlib import Path
from urllib.parse import quote

import requests

from .config import ROOT
from .sources import Article, clean_text
from .subjects import SUBJECT_NAMES

log = logging.getLogger(__name__)

TOPICS_PATH = ROOT / "topics.json"
WIKI_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"
WIKI_ONTHISDAY = "https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/{mm}/{dd}"
WIKI_PAGE = "https://en.wikipedia.org/wiki/{title}"

OUTAGE_ERRORS = 5        # this many connection errors before any success = Wikipedia is down
MIN_EXTRACT = 120        # shorter lead text is too thin to make a good card
MAX_EXTRACT = 1500
_SAFE = "_()',:-."       # characters Wikipedia leaves unescaped in titles

_INDIA = re.compile(
    r"\b(india|indian|delhi|mumbai|bombay|kolkata|calcutta|chennai|madras|bengal|punjab|"
    r"kashmir|mughal|maratha|gandhi|nehru|british raj|east india company|sikh|hyderabad|"
    r"assam|goa|ladakh|himalaya)\b", re.I)
_NOT_INDIA = re.compile(r"native american|american indian|indian wars|west indies|indian territory", re.I)


def topic_url(title: str) -> str:
    """The canonical URL we store as source_url (also used for 30-day de-duplication)."""
    return WIKI_PAGE.format(title=quote(title.strip().replace(" ", "_"), safe=_SAFE))


def load_topics(path: Path | None = None) -> dict[str, list[str]]:
    path = path or TOPICS_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        log.warning("topics file %s not found, evergreen topics disabled", path)
        return {}
    topics: dict[str, list[str]] = {}
    for subject, titles in raw.items():
        if subject not in SUBJECT_NAMES:
            log.warning("topics.json: unknown subject %r ignored", subject)
            continue
        seen: set[str] = set()
        clean: list[str] = []
        for t in titles:
            t = str(t).strip()
            if t and t not in seen:
                seen.add(t)
                clean.append(t)
        topics[subject] = clean
    return topics


def ordered_titles(subject: str, titles: list[str], seen_urls: set[str]) -> list[str]:
    """Stable shuffle per subject, unused topics first, recently used ones last.

    The shuffle is seeded by the subject name, so the order never changes between runs
    (a --force rebuild of the same day picks the same topics).
    """
    shuffled = list(titles)
    random.Random(f"acenews:{subject}").shuffle(shuffled)
    unseen = [t for t in shuffled if topic_url(t) not in seen_urls]
    used = [t for t in shuffled if topic_url(t) in seen_urls]
    return unseen + used


def fetch_summary(
    title: str,
    session: requests.Session,
    timeout: int,
    subject: str,
    errors: list | None = None,
) -> Article | None:
    """Wikipedia lead summary -> Article. None for 404s, disambiguation pages and thin stubs.

    Connection problems (not 404s) are also recorded in `errors` so callers can detect an outage.
    """
    url = WIKI_SUMMARY.format(title=quote(title.strip().replace(" ", "_"), safe=_SAFE))
    try:
        resp = session.get(url, timeout=timeout, headers={"Accept": "application/json"})
        if resp.status_code != 200:
            log.info("evergreen: %r -> HTTP %s, skipped", title, resp.status_code)
            return None
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        log.info("evergreen: %r failed: %s", title, exc)
        if errors is not None:
            errors.append(exc)
        return None
    if data.get("type") == "disambiguation":
        log.info("evergreen: %r is a disambiguation page, skipped", title)
        return None
    extract = clean_text(data.get("extract") or "")
    if len(extract) < MIN_EXTRACT:
        log.info("evergreen: %r has too little text, skipped", title)
        return None
    return Article(
        title=clean_text(data.get("title") or title),
        link=topic_url(title),
        summary=extract[:MAX_EXTRACT],
        published=None,
        source="Wikipedia",
        weight=1.0,
        subject=subject,
        evergreen=True,
    )


def fetch_on_this_day(day: str, session: requests.Session, timeout: int, limit: int = 1) -> list[Article]:
    """Events that happened on this calendar date and have an Indian angle -> History cards."""
    d = date.fromisoformat(day)
    url = WIKI_ONTHISDAY.format(mm=f"{d.month:02d}", dd=f"{d.day:02d}")
    try:
        resp = session.get(url, timeout=timeout, headers={"Accept": "application/json"})
        if resp.status_code != 200:
            log.info("on-this-day: HTTP %s", resp.status_code)
            return []
        events = resp.json().get("events") or []
    except Exception as exc:  # noqa: BLE001
        log.info("on-this-day failed: %s", exc)
        return []

    picked: list[Article] = []
    for ev in sorted(events, key=lambda e: e.get("year") or 0, reverse=True):
        text = clean_text(ev.get("text") or "")
        if not text or not _INDIA.search(text) or _NOT_INDIA.search(text):
            continue
        pages = [p for p in (ev.get("pages") or []) if isinstance(p, dict)]
        page = next((p for p in pages if _INDIA.search(p.get("extract") or "")), pages[0] if pages else None)
        link = ((page or {}).get("content_urls") or {}).get("desktop", {}).get("page")
        if not link:
            continue
        year = ev.get("year")
        extra = clean_text((page or {}).get("extract") or "")
        summary = f"On {d.day} {d.strftime('%B')} {year}: {text}. {extra}".strip()
        picked.append(Article(
            title=f"On this day in {year}", link=link, summary=summary[:MAX_EXTRACT], published=None,
            source="Wikipedia", weight=1.0, subject="History", evergreen=True,
        ))
        if len(picked) >= limit:
            break
    return picked


def fetch_evergreen(
    day: str,
    quotas: dict[str, int],
    seen_urls: set[str],
    session: requests.Session,
    timeout: int,
    spares: int = 1,
    topics: dict[str, list[str]] | None = None,
    extra_attempts: int = 4,
) -> list[Article]:
    """Collect quota+spares evergreen Articles for every subject (best effort)."""
    topics = load_topics() if topics is None else topics
    out: list[Article] = []
    errors: list = []          # connection failures; with no success at all this means Wikipedia is down
    for subject, quota in quotas.items():
        want = quota + spares
        got: list[Article] = []
        if subject == "History":
            got.extend(a for a in fetch_on_this_day(day, session, timeout) if a.link not in seen_urls)
        attempts = 0
        for title in ordered_titles(subject, topics.get(subject, []), seen_urls):
            if len(got) >= want or attempts >= want + extra_attempts:
                break
            if not out and not got and len(errors) >= OUTAGE_ERRORS:
                break
            attempts += 1
            art = fetch_summary(title, session, timeout, subject, errors)
            if art is not None:
                got.append(art)
        log.info("evergreen %s: %d/%d topics ready", subject, len(got), want)
        out.extend(got)
        if not out and len(errors) >= OUTAGE_ERRORS:
            log.warning("Wikipedia looks unreachable (%d connection errors, no success), "
                        "skipping evergreen topics for today", len(errors))
            break
    return out


def check_topics(session: requests.Session, timeout: int, topics: dict[str, list[str]] | None = None) -> int:
    """Print every topic that does not resolve (used by `python main.py --check-topics`)."""
    topics = load_topics() if topics is None else topics
    bad = 0
    for subject, titles in topics.items():
        for title in titles:
            if fetch_summary(title, session, timeout, subject) is None:
                bad += 1
                print(f"FAIL  {subject:<12} {title}")
    total = sum(len(v) for v in topics.values())
    print(f"\n{total - bad}/{total} topics OK, {bad} need fixing or removing in topics.json")
    return bad
