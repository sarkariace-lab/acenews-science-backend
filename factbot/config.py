from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent.parent

USER_AGENT = (
    "Mozilla/5.0 (compatible; AceNewsFactBot/1.0; +https://github.com/sarkariace-lab)"
)

# Feed lists loaded by load_sources(); missing files are skipped.
SOURCE_FILES = ("sources.json", "sources_subjects.json")


@dataclass(frozen=True)
class Settings:
    facts_per_subject: int = 0      # 0 = use each subject's own quota from subjects.py
    min_facts: int = 12             # below this the run is treated as a failure
    spares: int = 4                 # extra candidates per subject (AI skips / quality check drops about half)
    max_age_days: int = 3           # ignore news older than this
    dedupe_days: int = 30           # do not repeat a source URL used in the last N days
    min_score: float = 1.5          # ignore news that scores below this
    min_keyword_score: float = 2.5  # news needs at least this much subject-keyword evidence
    request_timeout: int = 20
    collection: str = "science_facts"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    pexels_api_key: str = ""        # the clips behind the stories, see clips.py
    pixabay_api_key: str = ""       # optional: the app asks Pixabay when Pexels does not answer


def load_settings() -> Settings:
    return Settings(
        facts_per_subject=int(os.getenv("FACTS_PER_SUBJECT", "0") or 0),
        collection=os.getenv("FIRESTORE_COLLECTION", "science_facts"),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        pexels_api_key=os.getenv("PEXELS_API_KEY", "").strip(),
        pixabay_api_key=os.getenv("PIXABAY_API_KEY", "").strip(),
    )


def load_sources(path: Path | None = None) -> list[dict]:
    """Enabled feeds from sources.json + sources_subjects.json (duplicates by URL dropped)."""
    paths = [path] if path else [ROOT / name for name in SOURCE_FILES]
    sources: list[dict] = []
    seen_urls: set[str] = set()
    for p in paths:
        if not p.exists():
            continue
        with open(p, encoding="utf-8") as fh:
            for item in json.load(fh):
                if item.get("enabled", True) and item.get("url") not in seen_urls:
                    seen_urls.add(item.get("url"))
                    sources.append(item)
    return sources
