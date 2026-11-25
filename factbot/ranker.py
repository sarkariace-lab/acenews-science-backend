"""Score articles for exam relevance and pick a varied top-N, or a fixed quota per subject."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .sources import Article
from .subjects import SUBJECT_NAMES, canonical_subject, news_caps, quotas as default_quotas

# subject -> {keyword: weight}. Edit freely: this is the "taste" of your app.
# A keyword counts double when it is in the title.
KEYWORDS: dict[str, dict[str, float]] = {
    "Polity": {
        "constitution": 2, "constitutional": 2, "parliament": 2, "lok sabha": 2.5,
        "rajya sabha": 2.5, "supreme court": 2, "high court": 1.5, "amendment": 2,
        "election commission": 2.5, "president": 1, "governor": 1, "ordinance": 2,
        "fundamental rights": 3, "cag": 2, "niti aayog": 2, "panchayat": 2, "federalism": 2,
        "delimitation": 2.5, "citizenship": 2, "uniform civil code": 3, "judiciary": 1.5,
        "speaker": 1, "bill": 1, "article 370": 3, "tribunal": 1.5, "lokpal": 2.5, "rti": 2,
        "census": 1.5, "attorney general": 2, "cabinet": 1,
    },
    "History": {
        "freedom struggle": 3, "freedom fighter": 2.5, "gandhi": 1.5, "nehru": 1.5,
        "independence": 1, "british rule": 2.5, "colonial": 1.5, "revolt": 1.5, "1857": 2.5,
        "swadeshi": 3, "quit india": 3, "ambedkar": 2, "sardar patel": 2.5,
        "subhas chandra bose": 3, "archaeological": 2, "asi": 1, "monument": 1.5,
        "heritage": 1.5, "unesco": 1.5, "inscription": 2, "mughal": 2, "harappan": 3,
        "indus valley": 3, "maurya": 2.5, "gupta": 2, "chola": 2.5, "vijayanagara": 2.5,
        "ancient": 1, "medieval": 1.5, "excavation": 2, "dynasty": 2, "temple": 1,
        "jallianwala": 3,
    },
    "Geography": {
        "river": 1.5, "mountain": 1.5, "himalaya": 2, "himalayan": 2, "plateau": 2,
        "monsoon": 2, "cyclone": 2.5, "earthquake": 2, "volcano": 2.5, "island": 1.5,
        "ocean": 1.5, "strait": 2.5, "delta": 2, "drought": 1.5, "flood": 1.5, "desert": 1.5,
        "latitude": 2, "tectonic": 2.5, "coastal": 1, "lake": 1.5, "imd": 2.5,
        "western ghats": 3, "eastern ghats": 3, "ganga": 2, "brahmaputra": 2.5,
        "cloudburst": 2.5, "landslide": 2, "tsunami": 2.5, "el nino": 3, "la nina": 3,
        "arctic": 1.5, "antarctica": 2, "mineral": 1.5, "soil": 1,
    },
    "Economy": {
        "gdp": 2.5, "rbi": 3, "reserve bank": 3, "repo rate": 3, "inflation": 2, "budget": 1.5,
        "gst": 2.5, "fiscal": 2, "sebi": 3, "msp": 3, "exports": 1.5, "imports": 1.5,
        "trade deficit": 2.5, "fdi": 2.5, "banking": 1.5, "upi": 2.5, "npa": 2.5,
        "monetary policy": 3, "economic survey": 3, "imf": 2, "world bank": 2, "tax": 1,
        "subsidy": 1.5, "msme": 2, "rupee": 1.5, "current account": 2.5, "sensex": 1,
        "nifty": 1, "unemployment": 1.5, "poverty": 1.5, "agriculture": 1, "pm-kisan": 2.5,
        "disinvestment": 3,
    },
    "Environment": {
        "climate": 2, "carbon": 1.5, "emission": 1.5, "ozone": 2, "glacier": 1.5, "ipcc": 3,
        "cop": 1, "net zero": 2, "renewable": 1.5, "solar": 1.5, "hydrogen": 2,
        "ev ": 1, "wetland": 2, "ramsar": 3, "pollution": 1.5, "coral": 1.5, "forest": 1.5,
        "biosphere": 2, "tiger reserve": 3, "national park": 2.5, "wildlife sanctuary": 2.5,
        "unfccc": 3, "cites": 2.5, "mangrove": 2.5, "aqi": 2, "air quality": 2,
        "deforestation": 2, "plastic": 1.5, "e-waste": 2, "biodiversity": 2, "wildlife": 1.5,
    },
    "Biology": {
        "vaccine": 2, "virus": 1.5, "who ": 1.5, "icmr": 3, "aiims": 1.5, "genome": 2,
        "dna": 1.5, "crispr": 2, "gene": 1.5, "cancer": 1.5, "antibiotic": 2, "species": 1.5,
        "iucn": 2.5, "endangered": 2, "disease": 1, "malaria": 2, "tuberculosis": 2,
        "drug": 1, "stem cell": 1.5, "icar": 2, "pandemic": 2, "outbreak": 2, "bacteria": 1.5,
        "evolution": 1.5, "fossil": 1.5, "protein": 1.5, "nipah": 2.5, "dengue": 2,
        "zoonotic": 2,
    },
    "Science": {
        "nobel": 3, "physics": 1.5, "chemistry": 1.5, "particle": 1.5, "cern": 2.5,
        "higgs": 2, "superconductor": 2.5, "graphene": 2, "laser": 1.5, "element": 1,
        "isotope": 2, "gravitational": 2, "ligo": 2, "periodic table": 2, "material": 0.5,
        "discovery": 0.5, "csir": 2,
    },
    "Space": {
        "isro": 3, "chandrayaan": 3, "gaganyaan": 3, "aditya-l1": 3, "nisar": 2,
        "satellite": 1.5, "rocket": 1.5, "launch": 1, "nasa": 1.5, "mars": 1.5,
        "moon": 1.5, "lunar": 1.5, "space": 1, "asteroid": 1.5, "telescope": 1.5,
        "astronaut": 1.5, "orbit": 1, "pslv": 3, "gslv": 3, "iss": 1, "galaxy": 1,
        "spacecraft": 1.5,
    },
    "Technology": {
        "artificial intelligence": 2, " ai ": 1.5, "quantum": 2.5, "semiconductor": 2.5,
        "chip": 1, "supercomputer": 2, "5g": 1.5, "6g": 1.5, "robot": 1,
        "blockchain": 1, "cyber": 1, "drone": 1, "battery": 1.5, "lithium": 1.5,
        "nanotechnology": 2, "3d print": 1, "digital india": 2, "meity": 2,
    },
    "Defence": {
        "drdo": 3, "missile": 2, "agni": 2, "brahmos": 2.5, "hypersonic": 2,
        "nuclear": 2, "reactor": 1.5, "uranium": 1.5, "thorium": 2, "fusion": 1.5,
        "iter": 1.5, "bhabha": 2, "defence": 1, "navy": 0.5, "radar": 1,
        "indian army": 2, "air force": 1.5, "ins ": 2, "tejas": 2.5, "rafale": 2.5,
        "submarine": 2, "dac": 2,
    },
}

INDIA_BONUS_WORDS = ("india", "indian", "iit", "iisc", "csir", "dst ", "isro", "drdo", "icmr")

JUNK_WORDS = (
    "celebrity", "horoscope", "zodiac", "bollywood", "cricket", "ipl ", "coupon",
    "deal of", "discount", "review:", "gaming", "playstation", "xbox", "netflix",
)

EVERGREEN_SCORE = 50.0   # evergreen topics are pre-selected, they only need to sort before news


@dataclass
class Candidate:
    article: Article
    score: float
    category: str            # one of SUBJECT_NAMES
    hits: float = 0.0        # keyword evidence for `category` (0 for evergreen items)


def _hits(text: str, keyword: str) -> int:
    if keyword.endswith(" ") or keyword.startswith(" "):
        return text.count(keyword)
    plural = r"(?:s|es)?" if len(keyword) >= 5 else ""      # "forests" counts as "forest"
    return len(re.findall(r"\b" + re.escape(keyword) + plural + r"\b", text))


def score_article(article: Article, now: datetime | None = None) -> Candidate:
    now = now or datetime.now(timezone.utc)

    if article.evergreen:
        subject = canonical_subject(article.subject, default="Science")
        return Candidate(article, EVERGREEN_SCORE, subject, 0.0)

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

    hint = canonical_subject(article.subject)
    if hint and cat_scores.get(hint, 0) > 0:
        cat_scores[hint] += 1.5   # the feed is about this subject: break ties its way

    best_cat, best = max(cat_scores.items(), key=lambda kv: kv[1])
    total = sum(cat_scores.values())
    category = best_cat if best > 0 else "Science"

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
    return Candidate(article, score, category, best)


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
    """Best n articles overall with a per-category cap (used when subjects do not matter)."""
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


def select_by_subject(
    articles: list[Article],
    quotas: dict[str, int] | None,
    seen_urls: set[str],
    min_score: float,
    now: datetime | None = None,
    min_hits: float = 2.5,
    spares: int = 1,
    news_cap: dict[str, int] | None = None,
) -> list[Candidate]:
    """Candidates grouped by subject (in app ring order), quota + spares for each.

    Per subject the priority is: best news (at most `news_cap`), then evergreen topics,
    then any leftover news. News must show real subject-keyword evidence (`min_hits`),
    otherwise a Polity feed full of general politics would flood the day.
    Evergreen topics bypass the seen-URL filter: fetch_evergreen already ordered unused
    topics first and only repeats old ones once a subject's topic bank is exhausted.
    """
    quotas = quotas or default_quotas()
    news_cap = news_cap or news_caps()
    scored = [score_article(a, now) for a in articles if a.evergreen or a.link not in seen_urls]

    news = [c for c in scored if not c.article.evergreen
            and c.score >= min_score and c.hits >= min_hits]
    news.sort(key=lambda c: c.score, reverse=True)
    unique_news: list[Candidate] = []
    for cand in news:
        if any(_similar(cand.article.title, u.article.title) or cand.article.link == u.article.link
               for u in unique_news):
            continue
        unique_news.append(cand)
    evergreen = [c for c in scored if c.article.evergreen]   # keep the order we were given

    pool: list[Candidate] = []
    for subject in SUBJECT_NAMES:
        quota = quotas.get(subject, 0)
        if quota <= 0:
            continue
        subj_news = [c for c in unique_news if c.category == subject]
        subj_ever = [c for c in evergreen if c.category == subject]
        cap = news_cap.get(subject, quota)
        ordered = subj_news[:cap] + subj_ever + subj_news[cap:]
        pool.extend(ordered[: quota + spares])
    return pool
