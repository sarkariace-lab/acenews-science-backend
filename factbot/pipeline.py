"""The daily job: fetch news + evergreen topics -> pick per subject -> enrich -> save."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from functools import partial

import requests

from . import ai, clips, evergreen, guarded, proofread
from .config import ROOT, Settings, load_sources
from .ranker import Candidate, select_by_subject
from .sources import Article, fetch_all, fetch_body, make_session
from .store import urls_of
from .subjects import SUBJECT_BY_NAME, SUBJECT_NAMES, SUBJECT_ORDER, news_caps, quotas

log = logging.getLogger(__name__)

SCHEMA_VERSION = 3
MAX_IMAGE_TRIES = 3


def _find_image(card: dict, subject: str, image_fn, used_ids: set[int]) -> dict | None:
    """Only category queries are eligible."""
    queries = []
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
            **{k:card[k] for k in ("exam_relevance_score","exam_relevant","hero_eligible","key_takeaway","quality_report") if k in card},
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


def choose_clips(settings: Settings, payload: dict, used: set[str], plan: dict | None = None) -> dict[str, int]:
    sites = clips.Sites(settings.pexels_api_key, settings.pixabay_api_key)
    with requests.Session() as transport:
        ask = partial(guarded.generate, settings, transport, careful=True) if settings.gemini_api_key else None
        return clips.attach(payload, sites, ask, used=used, plan=plan, keep=plan is not None)


TEXTS = proofread.SIZES


def correct(payload: dict, plan: dict) -> None:
    """Corrections made by hand after a look at the source: {order: {"title", "fact", "why_it_matters"}},
    or {order: {"drop": "the reason"}} for a story that must not stay."""
    facts = []
    for card in payload["facts"]:
        row = plan.get(str(card["order"])) or {}
        if row.get("drop"):
            log.info("taken out: story %s, %s", card["order"], row["drop"])
            continue
        for field, size in TEXTS.items():
            if field in row:
                if len(row[field] or "") > size:
                    raise ValueError(f"{field} of story {card['order']} is longer than {size}")
                card[field] = row[field] or None
                card.pop("hi", None)                 # the translation said the old thing
                if field == "why_it_matters":
                    card["key_takeaway"] = card[field]
        facts.append(card)
    rings = []
    for ring in payload["subjects"]:
        own = [c for c in facts if c["subject"] == ring["name"]]
        for n, card in enumerate(own, 1):
            card["subject_order"] = n
        if own:
            rings.append({**ring, "count": len(own)})
    payload.update(facts=facts, subjects=rings, count=len(facts))


def remake_clips(settings: Settings, store, day: str, save: bool = True) -> dict | None:
    """New clips for a published day. If there is a plans/DAY.json, only what it names changes."""
    payload = store.load(day)
    if not payload or not payload.get("facts"):
        log.error("%s has no stories", day)
        return None
    file = ROOT / "plans" / f"{day}.json"
    plan = json.loads(file.read_text(encoding="utf-8")) if file.exists() else None
    correct(payload, plan or {})
    choose_clips(settings, payload, clips.clips_of(store.recent_facts(day, settings.dedupe_days)), plan)
    if save:
        store.save_clips(day, payload)
        log.info("saved the clips of %s", day)
    return payload


def check_texts(settings: Settings, store, day: str, save: bool = True) -> dict | None:
    """Compares the stories of a published day with their sources once more and corrects their texts."""
    payload = store.load(day)
    if not payload or not payload.get("facts"):
        log.error("%s has no stories", day)
        return None
    _, _, configs, _, crawl = guarded.prepare(settings, store, day, load_sources())
    old = payload["facts"]
    with requests.Session() as transport:
        ask = partial(guarded.generate, settings, transport)
        new = proofread.compare(old, [guarded.source_again(card, crawl, configs) for card in old],
                                ask, partial(ask, careful=True))
    correct(payload, {str(a["order"]): {"drop": "see above"} if b is None else
                      {k: b[k] for k in TEXTS if (a.get(k) or None) != b[k]} for a, b in zip(old, new)})
    if save:
        store.save_clips(day, payload)
        log.info("saved the texts of %s", day)
    return payload


def check_clips(settings: Settings, payload: dict, say=print) -> int:
    """Plays the part of the app: how many stories lead it to the clip that was chosen for them?"""
    sites, right = clips.Sites(settings.pexels_api_key, settings.pixabay_api_key), 0
    for card in payload["facts"]:
        clip = clips.shown(card, sites)
        same = bool(clip) and card["image"].get("asset_id") == "video-" + clip.uid
        right += same
        say(f"{'ok   ' if same else 'OTHER'} {card['subject']:<12}{card['title'][:44]:<46}"
            f"{card['image'].get('query') or '-':<28}{clip.words[:60] if clip else 'no clip'}")
    say(f"{right} of {len(payload['facts'])} stories lead to their clip")
    return right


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

    db,blocks,configs,sources,crawl = guarded.prepare(settings,store,day,load_sources())
    session = session or crawl
    articles = [a for a in fetch_all(sources, session, settings.request_timeout, settings.max_age_days) if guarded.allowed(blocks,a)]
    log.info("fetched %d fresh news articles in total", len(articles))
    recent = store.recent_facts(day, settings.dedupe_days)
    seen = urls_of(recent)

    # Evergreen topics (Polity, History, Geography...) so every subject has stories every day.
    try:
        topics = [] if guarded.S.blocked(blocks,"https://en.wikipedia.org/","Wikipedia") else evergreen.fetch_evergreen(
            day, quotas(settings.facts_per_subject), seen, session,
            settings.request_timeout, spares=settings.spares,
        )
    except Exception as exc:  # noqa: BLE001 - never lose the day because of this
        log.warning("evergreen topics failed: %s", exc)
        topics = []
    log.info("fetched %d evergreen topics", len(topics))

    def enrich_fn(pool: list[Candidate]) -> list[dict | None]:
        cards = guarded.enrich(pool,session,configs,settings)
        if db:
            rejected=[c for c,card in zip(pool,cards) if not card]
            if rejected:
                db.collection("rejections").document().set({"day":day,"reasons":["story_generation_or_gate"],"ids":[guarded.M.digest(c.article.link) for c in rejected]})
        return cards

    topics=[a for a in topics if guarded.allowed(blocks,a)]
    payload = build_payload(settings, day, articles + topics, seen, enrich_fn)
    if payload is None:
        return None

    choose_clips(settings, payload, clips.clips_of(recent))
    if db:
        current=guarded.S.blocklist(db)
        if any(guarded.S.blocked(current,c["source_url"],c["source_name"]) for c in payload["facts"]):
            raise ValueError("blocked story")
    store.save(day, payload)
    log.info("saved %d facts in %d subjects for %s", payload["count"], len(payload["subjects"]), day)

    # Retention is a separate operator action after a verified database export.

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
