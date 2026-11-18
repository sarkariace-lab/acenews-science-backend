"""Score articles for exam relevance and pick a varied top-N."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .sources import Article

# category -> {keyword: weight}. Edit freely: this is the "taste" of your app.
KEYWORDS: dict[str, dict[str, float]] = {
    "Space": {
        "isro": 3, "chandrayaan": 3, "gaganyaan": 3, "aditya-l1": 3, "nisar": 2,
        "satellite": 1.5, "rocket": 1.5, "launch": 1, "nasa": 1.5, "mars": 1.5,
        "moon": 1.5, "lunar": 1.5, "space": 1, "asteroid": 1.5, "telescope": 1.5,
        "astronaut": 1.5, "orbit": 1, "pslv": 3, "gslv": 3, "iss": 1, "galaxy": 1,
    },
    "Defence & Nuclear": {
        "drdo": 3, "missile": 2, "agni": 2, "brahmos": 2.5, "hypersonic": 2,
        "nuclear": 2, "reactor": 1.5, "uranium": 1.5, "thorium": 2, "fusion": 1.5,
        "iter": 1.5, "bhabha": 2, "defence": 1, "navy": 0.5, "radar": 1,
    },
    "Biology & Health": {
        "vaccine": 2, "virus": 1.5, "who ": 1.5, "icmr": 3, "aiims": 1.5,
        "genome": 2, "dna": 1.5, "crispr": 2, "gene": 1.5, "cancer": 1.5,
        "antibiotic": 2, "species": 1.5, "iucn": 2.5, "endangered": 2,
        "disease": 1, "malaria": 2, "tuberculosis": 2, "drug": 1, "stem cell": 1.5,
        "biodiversity": 2, "wildlife": 1, "csir": 3, "icar": 2,
    },
    "Environment & Climate": {
        "climate": 2, "carbon": 1.5, "emission": 1.5, "ozone": 2, "glacier": 2,
        "ipcc": 3, "cop": 1, "net zero": 2, "renewable": 1.5, "solar": 1.5,
        "hydrogen": 2, "ev ": 1, "wetland": 2, "ramsar": 3, "monsoon": 1.5,
        "imd": 2, "pollution": 1.5, "coral": 1.5, "forest": 1, "biosphere": 2,
    },
    "Technology & AI": {
        "artificial intelligence": 2, " ai ": 1.5, "quantum": 2.5, "semiconductor": 2.5,
        "chip": 1, "supercomputer": 2, "5g": 1.5, "6g": 1.5, "robot": 1,
        "blockchain": 1, "cyber": 1, "drone": 1, "battery": 1.5, "lithium": 1.5,
        "nanotechnology": 2, "3d print": 1, "digital india": 2, "meity": 2,
    },
    "Physics & Chemistry": {
        "nobel": 3, "physics": 1.5, "chemistry": 1.5, "particle": 1.5,
        "cern": 2.5, "higgs": 2, "superconductor": 2.5, "graphene": 2,
        "laser": 1.5, "element": 1, "isotope": 2, "gravitational": 2, "ligo": 2,
        "periodic table": 2, "material": 0.5, "discovery": 0.5,
    },
}

INDIA_BONUS_WORDS = ("india", "indian", "iit", "iisc", "csir", "dst ", "isro", "drdo", "icmr")

JUNK_WORDS = (
    "celebrity", "horoscope", "zodiac", "bollywood", "cricket", "ipl ", "coupon",
    "deal of", "discount", "review:", "gaming", "playstation", "xbox", "netflix",
)


@dataclass
class Candidate:
    article: Article
    score: float
    category: str


def _hits(text: str, keyword: str) -> int:
    if keyword.endswith(" ") or keyword.startswith(" "):
        return text.count(keyword)
    return len(re.findall(r"\b" + re.escape(keyword) + r"\b", text))


def score_article(article: Article, now: datetime | None = None) -> Candidate:
    now = now or datetime.now(timezone.utc)
    title = f" {article.title.lower()} "
    body = f" {article.summary.lower()} "

    cat_scores: dict[str, float] = {}
    for category, words in KEYWORDS.items():
        total = 0.0
        for word, weight in words.items():
            if _hits(title, word):
                total += weight * 2
            if _hits(body, word):
                total += weight
        cat_scores[category] = total

    best_cat, best = max(cat_scores.items(), key=lambda kv: kv[1])
    total = sum(cat_scores.values())
    category = best_cat if best > 0 else "General Science"

    score = min(total, 12.0) + article.weight
    if any(w in title or w in body for w in INDIA_BONUS_WORDS):
        score += 1.5
    if any(w in title for w in JUNK_WORDS):
        score -= 6

    if article.published:
        age_h = (now - article.published).total_seconds() / 3600
        if age_h < 24:
            score += 2
        elif age_h < 48:
            score += 1
    return Candidate(article, score, category)


def _tokens(title: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", title.lower()) if len(t) > 2}


def _similar(a: str, b: str, threshold: float = 0.6) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= threshold


def select_top(
    articles: list[Article],
    n: int,
    seen_urls: set[str],
    min_score: float,
    now: datetime | None = None,
    per_category_cap: int = 2,
) -> list[Candidate]:
    scored = [score_article(a, now) for a in articles if a.link not in seen_urls]
    scored = [c for c in scored if c.score >= min_score]
    scored.sort(key=lambda c: c.score, reverse=True)

    unique: list[Candidate] = []
    for cand in scored:
        if any(_similar(cand.article.title, u.article.title) for u in unique):
            continue
        if any(cand.article.link == u.article.link for u in unique):
            continue
        unique.append(cand)

    chosen: list[Candidate] = []
    counts: dict[str, int] = {}
    for cand in unique:  # pass 1: respect the per-category cap for variety
        if len(chosen) >= n:
            break
        if counts.get(cand.category, 0) < per_category_cap:
            chosen.append(cand)
            counts[cand.category] = counts.get(cand.category, 0) + 1
    for cand in unique:  # pass 2: fill remaining slots with best leftovers
        if len(chosen) >= n:
            break
        if cand not in chosen:
            chosen.append(cand)
    return chosen
