"""Pexels image fetcher for science fact cards.

Fetches one portrait-oriented image per fact from the Pexels API.
Gracefully returns None on any error so images are always optional.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import requests

log = logging.getLogger(__name__)

PEXELS_SEARCH_URL = "https://api.pexels.com/v1/search"

# Subject -> fallback query when the article's image_query is empty
SUBJECT_FALLBACK_QUERIES: dict[str, str] = {
    "Space": "galaxy nebula night sky",
    "Physics": "quantum physics energy abstract",
    "Chemistry": "molecules science laboratory",
    "Biology": "dna genetics biology nature",
    "Environment": "nature landscape forest mountains",
    "Health": "medical science dna health",
    "Technology": "futuristic technology circuit computer",
    "Defence": "aerospace defence jet sky",
    "General Science": "science research cosmos",
}


def fetch_image(
    query: str,
    pexels_key: str,
    session: "requests.Session",
    used_ids: set[int] | None = None,
    timeout: int = 15,
) -> dict | None:
    """Fetch a Pexels image for *query*.

    Args:
        query: 2-3 keyword search string.
        pexels_key: Pexels API key.
        session: requests.Session to reuse.
        used_ids: Set of Pexels photo IDs already used today; updated in-place.
        timeout: HTTP timeout in seconds.

    Returns:
        dict with keys {url, thumb_url, avg_color, credit_name, credit_url,
        provider, query}, or None on any error / no results.
    """
    if not pexels_key:
        return None
    if used_ids is None:
        used_ids = set()

    try:
        resp = session.get(
            PEXELS_SEARCH_URL,
            headers={"Authorization": pexels_key},
            params={
                "query": query,
                "orientation": "portrait",
                "per_page": 15,
                "size": "medium",          # avoids tiny thumbnails; medium ~= 1200px
            },
            timeout=timeout,
        )
        if not resp.ok:
            log.warning("Pexels API returned HTTP %s for query %r", resp.status_code, query)
            return None

        data = resp.json()
        photos = data.get("photos") or []
        if not photos:
            log.debug("Pexels: no results for query %r", query)
            return None

        for photo in photos:
            photo_id = photo.get("id")
            if photo_id in used_ids:
                continue
            # Pick portrait thumbnail; fall back to medium
            src = photo.get("src", {})
            thumb_url = src.get("portrait") or src.get("medium") or src.get("original", "")
            url = src.get("original") or src.get("large2x") or thumb_url
            if not url:
                continue

            used_ids.add(photo_id)
            return {
                "url": url,
                "thumb_url": thumb_url,
                "avg_color": photo.get("avg_color", ""),
                "credit_name": photo.get("photographer", ""),
                "credit_url": photo.get("photographer_url", ""),
                "provider": "pexels",
                "query": query,
            }

        log.debug("Pexels: all %d results for %r already used", len(photos), query)
        return None

    except Exception as exc:  # noqa: BLE001
        log.warning("Pexels fetch failed for query %r: %s", query, exc)
        return None
