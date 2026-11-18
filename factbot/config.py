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


@dataclass(frozen=True)
class Settings:
    facts_per_day: int = 5          # target number of story cards per day
    min_facts: int = 3              # below this the run is treated as a failure
    max_age_days: int = 3           # ignore articles older than this
    dedupe_days: int = 30           # do not repeat a source URL used in the last N days
    min_score: float = 1.5          # ignore articles that look irrelevant for exams
    request_timeout: int = 20
    collection: str = "science_daily"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    pexels_api_key: str = ""        # Pexels API key for image fetching


def load_settings() -> Settings:
    return Settings(
        facts_per_day=int(os.getenv("FACTS_PER_DAY", "5")),
        collection=os.getenv("FIRESTORE_COLLECTION", "science_daily"),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip(),
        pexels_api_key=os.getenv("PEXELS_API_KEY", "").strip(),
    )


def load_sources(path: Path | None = None) -> list[dict]:
    path = path or ROOT / "sources.json"
    with open(path, encoding="utf-8") as fh:
        items = json.load(fh)
    return [s for s in items if s.get("enabled", True)]
