"""The daily job: fetch -> rank -> enrich -> save."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

import requests

from . import ai
from . import images as img
from .config import Settings, load_sources
from .ranker import Candidate, select_top
from .sources import Article, fetch_all, fetch_body, make_session

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2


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

    image_fn: optional callable(query, session, used_ids) -> dict|None.
              Defaults to None (images skipped).  Pass images.fetch_image in production.
    """
    now = now or datetime.now(timezone.utc)
    # Ask for a couple of spares: Gemini may skip an off-topic article.
    pool = select_top(articles, settings.facts_per_day + 2, seen_urls, settings.min_score, now)
    if not pool:
        log.error("no usable articles found")
        return None

    cards = enrich_fn(pool)
    facts: list[dict] = []
    used_image_ids: set[int] = set()

    for cand, card in zip(pool, cards):
        if card is None:
            continue

        # --- image ---
        image = None
        if image_fn is not None:
            query = card.get("image_query") or img.SUBJECT_FALLBACK_QUERIES.get(
                card.get("subject", ""), "science research"
            )
            try:
                image = image_fn(query, used_image_ids)
            except Exception as exc:  # noqa: BLE001
                log.warning("image fetch failed: %s", exc)

        order = len(facts) + 1
        fact_id = f"SF-{day.replace('-', '')}-{order}"

        facts.append({
            "id": fact_id,
            "order": order,
            "title": card.get("title", ""),
            "fact": card.get("fact", ""),
            "why_it_matters": card.get("why_it_matters", ""),
            "subject": card.get("subject", "Biology"),
            "exam_tags": card.get("exam_tags", []),
            "source_name": cand.article.source,
            "source_url": cand.article.link,
            "source_published_at": cand.article.published.isoformat() if cand.article.published else None,
            **({"image": image} if image is not None else {}),
        })

        if len(facts) == settings.facts_per_day:
            break

    if len(facts) < settings.min_facts:
        log.error("only %d facts produced (need at least %d)", len(facts), settings.min_facts)
        return None

    return {
        "date": day,
        "generated_at": now,
        "status": "published",
        "count": len(facts),
        "facts": facts,
        # Legacy fields kept for backward compat with older tests
        "is_active": True,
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
    log.info("fetched %d fresh articles in total", len(articles))
    seen = store.recent_urls(day, settings.dedupe_days)

    def enrich_fn(pool: list[Candidate]) -> list[dict | None]:
        bodies = [fetch_body(c.article.link, session, settings.request_timeout) for c in pool]
        return ai.enrich(pool, bodies, settings, session)

    # Build image_fn closure if PEXELS_API_KEY is available
    pexels_key = settings.pexels_api_key
    if pexels_key:
        def image_fn(query: str, used_ids: set[int]) -> dict | None:
            return img.fetch_image(query, pexels_key, session, used_ids, settings.request_timeout)
    else:
        image_fn = None

    payload = build_payload(settings, day, articles, seen, enrich_fn, image_fn=image_fn)
    if payload is None:
        return None

    store.save(day, payload)
    log.info("saved %d facts for %s", payload["count"], day)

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
            "status": "published",
        })
    except Exception as exc:  # noqa: BLE001
        log.warning("write_publication_state failed: %s", exc)

    return payload
