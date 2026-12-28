"""Asks every service one small question and says whether its key works. Never shows a key."""
from __future__ import annotations

import os

import requests

from . import ai
from .config import Settings


def check(settings: Settings, say=print) -> int:
    """Number of services that refused their key."""
    bad = 0
    ask = {"contents": [{"parts": [{"text": "Reply with the word ok."}]}]}
    if not settings.gemini_api_key:
        say("Gemini: no key")
        bad += 1
    else:
        states = set()
        for model in ai._model_chain(settings):
            try:
                r = requests.post(ai.GEMINI_URL.format(model=model), json=ask, timeout=60,
                                  headers={"x-goog-api-key": settings.gemini_api_key})
            except requests.RequestException as exc:
                say(f"Gemini {model}: {type(exc).__name__}")
                continue
            states.add(r.status_code)
            say(f"Gemini {model}: HTTP {r.status_code}" + ("" if r.ok else f" ({ai.refusal(r)})"))
        bad += bool(states & {400, 401, 403})
    for name, key, url, params, headers in (
        ("Pexels", settings.pexels_api_key, "https://api.pexels.com/videos/search",
         {"query": "forest", "per_page": 1}, {"Authorization": settings.pexels_api_key}),
        ("Pixabay", os.getenv("PIXABAY_API_KEY", "").strip(), "https://pixabay.com/api/videos/",
         {"key": os.getenv("PIXABAY_API_KEY", "").strip(), "q": "forest", "per_page": 3}, {}),
    ):
        if not key:
            say(f"{name}: no key")
            continue
        try:
            r = requests.get(url, params=params, headers=headers, timeout=30)
        except requests.RequestException as exc:
            say(f"{name}: {type(exc).__name__}")
            continue
        left = r.headers.get("X-Ratelimit-Remaining")
        say(f"{name}: HTTP {r.status_code}, requests left {left}")
        bad += r.status_code in (400, 401, 403)
    return bad
