"""The daily job: fetch news + evergreen topics -> pick per subject -> enrich -> save."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import requests

from . import ai, evergreen
from .config import Settings, load_sources
from .ranker import Candidate, select_by_subject
from .sources import Article, fetch_all, fetch_body, make_session
from .subjects import SUBJECT_BY_NAME, SUBJECT_NAMES, SUBJECT_ORDER, news_caps, quotas

log = logging.getLogger(__name__)

SCHEMA_VERSION = 3
MAX_IMAGE_TRIES = 3


def _find_image(card: dict, subject: str, image_fn, used_ids: set[int]) -> dict | None:
    """Try the AI's query first, then the subject's own queries (a few tries, best effort)."""
    queries = [card.get("image_query") or ""]
    queries += list(SUBJECT_BY_NAME[subject].image_queries)
    tried: list[str] = []
    for query in queries:
        query = query.strip()
        if not query or query in tried:
            continue
        tried.append(query)
        try:
            image = image_fn(query, used_ids)
        except Exception as exc:  # noqa: BLE001
            log.warning("image fetch failed: %s", exc)
            image = None
        if image is not None:
            return image
        if len(tried) >= MAX_IMAGE_TRIES:
            break
    return None


def build_payload(
    settings: Settings,
    day: str,
    articles: list[Article],
    seen_urls: set[str],
    enrich_fn,
    now: datetime | None = None,
    image_fn=None,
) -> dict | None:
    """Pure function (no network/DB) so it is easy to unit-test.

    articles: news items AND evergreen items (Article.evergreen=True) together.
    image_fn: optional callable(query, used_ids) -> dict|None. None = no images.
    """
    now = now or datetime.now(timezone.utc)
    quota = quotas(settings.facts_per_subject)

    # quota + spares per subject: the AI may skip an off-topic article
    pool = select_by_subject(
        articles, quota, seen_urls, settings.min_score, now,
        min_hits=settings.min_keyword_score, spares=settings.spares,
        news_cap=news_caps(settings.facts_per_subject),
    )
    if not pool:
        log.error("no usable articles found")
        return None

    cards = enrich_fn(pool)
    buckets: dict[str, list[dict]] = {name: [] for name in SUBJECT_NAMES}
    used_image_ids: set[int] = set()

    for cand, card in zip(pool, cards):
        if card is None:
            continue
        subject = card.get("subject") or cand.category
        bucket = buckets.get(subject)
        if bucket is None or len(bucket) >= quota.get(subject, 0):
            continue    # unknown subject, or the AI moved it into an already full subject

        image = _find_image(card, subject, image_fn, used_image_ids) if image_fn is not None else None
        bucket.append({
            "title": card.get("title", ""),
            "fact": card.get("fact", ""),
            "why_it_matters": card.get("why_it_matters", ""),
            "subject": subject,
            "exam_tags": card.get("exam_tags", []),
            "source_name": cand.article.source,
            "source_url": cand.article.link,
            "source_published_at": cand.article.published.isoformat() if cand.article.published else None,
            **({"image": image} if image is not None else {}),
        })

    # Final order: subjects in ring order, facts of one subject together.
    facts: list[dict] = []
    subjects: list[dict] = []
    compact_day = day.replace("-", "")
    for name in SUBJECT_NAMES:
        bucket = buckets[name]
        if not bucket:
            log.warning("subject %s has no facts today", name)
            continue
        first_image = next((f["image"] for f in bucket if f.get("image")), None)
        for idx, fact in enumerate(bucket, start=1):
            order = len(facts) + 1
            facts.append({"id": f"SF-{compact_day}-{order}", "order": order, "subject_order": idx, **fact})
        subj = SUBJECT_BY_NAME[name]
        subjects.append({
            "name": name,
            "emoji": subj.emoji,
            "order": SUBJECT_ORDER[name],
            "count": len(bucket),
            "cover_url": (first_image or {}).get("thumb_url") or (first_image or {}).get("url"),
            "cover_color": (first_image or {}).get("avg_color"),
        })

    if len(facts) < settings.min_facts:
        log.error("only %d facts produced (need at least %d)", len(facts), settings.min_facts)
        return None

    return {
        "date": day,
        "generated_at": now,
        "status": "published",
        "count": len(facts),
        "facts": facts,
        "subjects": subjects,       # one entry per story ring: the app can render these directly
        "is_active": True,          # legacy flag, kept for older app versions
        "schema_version": SCHEMA_VERSION,
    }


def run(
    settings: Settings,
    store,
    day: str,
    *,
    force: bool = False,
    session: requests.Session | None = None,
) -> dict | None:
    if not force and store.exists(day):
        log.info("%s already published, nothing to do (use --force to rebuild)", day)
        return {"skipped": True}

    session = session or make_session()
    sources = load_sources()
    articles = fetch_all(sources, session, settings.request_timeout, settings.max_age_days)
    log.info("fetched %d fresh news articles in total", len(articles))
    seen = store.recent_urls(day, settings.dedupe_days)

    # Evergreen topics (Polity, History, Geography...) so every subject has stories every day.
    try:
        topics = evergreen.fetch_evergreen(
            day, quotas(settings.facts_per_subject), seen, session,
            settings.request_timeout, spares=settings.spares,
        )
    except Exception as exc:  # noqa: BLE001 - never lose the day because of this
        log.warning("evergreen topics failed: %s", exc)
        topics = []
    log.info("fetched %d evergreen topics", len(topics))

    def enrich_fn(pool: list[Candidate]) -> list[dict | None]:
        # Evergreen items already carry their full text; only news pages are downloaded.
        bodies = ["" if c.article.evergreen else fetch_body(c.article.link, session, settings.request_timeout)
                  for c in pool]
        return ai.enrich(pool, bodies, settings, session)

    # Build image_fn closure if PEXELS_API_KEY is available
    pexels_key = settings.pexels_api_key
    if pexels_key:
        from . import images as img

        def image_fn(query: str, used_ids: set[int]) -> dict | None:
            return img.fetch_image(query, pexels_key, session, used_ids, settings.request_timeout)
    else:
        image_fn = None

    payload = build_payload(settings, day, articles + topics, seen, enrich_fn, image_fn=image_fn)
    if payload is None:
        return None

    store.save(day, payload)
    log.info("saved %d facts in %d subjects for %s", payload["count"], len(payload["subjects"]), day)

    # Clean up old docs (keep 60 days)
    try:
        store.cleanup_old_docs(day, keep_days=60)
    except Exception as exc:  # noqa: BLE001
        log.warning("cleanup_old_docs failed: %s", exc)

    # Write publication state
    try:
        store.write_publication_state({
            "day": day,
            "published_at": datetime.now(timezone.utc),
            "count": payload["count"],
            "subjects": [s["name"] for s in payload["subjects"]],
            "status": "published",
        })
    except Exception as exc:  # noqa: BLE001
        log.warning("write_publication_state failed: %s", exc)

    return payload
