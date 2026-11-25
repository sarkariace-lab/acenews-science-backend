"""The subjects of the story section: ONE ring per subject in the app.

Everything subject-related (daily quota, fallback hint, image queries, ring order)
lives here, so changing a subject never needs edits in five different files.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Subject:
    name: str                       # the value stored in Firestore `subject`
    emoji: str                      # shown on the ring
    quota: int                      # facts per day for this subject
    news_max: int                   # at most this many of them may come from news feeds
    hint: str                       # fallback "why_it_matters" (<= 90 chars)
    image_queries: tuple[str, ...]  # Pexels queries tried in order


# Order here = order of the rings in the app.
SUBJECTS: tuple[Subject, ...] = (
    Subject("Polity", "🏛️", 3, 1,
            "Note the Article, Act or constitutional body involved. Common Prelims theme.",
            ("indian parliament building", "supreme court india", "indian constitution book",
             "india flag government")),
    Subject("History", "📜", 3, 1,
            "Note the year, the person and the place. Dates and firsts are asked in exams.",
            ("ancient indian monument", "old fort india heritage", "historic indian architecture",
             "vintage india archive")),
    Subject("Geography", "🌏", 3, 1,
            "Note the location, the physical feature and where it lies on the map.",
            ("himalaya mountains landscape", "river valley aerial", "coastline ocean aerial",
             "desert dunes landscape")),
    Subject("Economy", "📈", 3, 2,
            "Note the body (RBI, SEBI, NITI), the scheme or index, and the key figure.",
            ("indian rupee currency", "stock market chart", "container port shipping",
             "factory industry india")),
    Subject("Environment", "🌿", 3, 2,
            "Note the report or convention, the year, the place and the key numbers.",
            ("forest canopy nature", "wildlife sanctuary", "glacier mountains climate",
             "wetland birds lake")),
    Subject("Biology", "🧬", 3, 2,
            "Note the organisation (ICMR, WHO, IUCN), the species or disease, and key data.",
            ("dna genetics biology", "microscope cells laboratory", "wildlife animal nature",
             "medical research laboratory")),
    Subject("Science", "⚗️", 2, 1,
            "Note the discovery, the institution and the scientific principle behind it.",
            ("quantum physics energy abstract", "chemistry laboratory glassware",
             "molecules science laboratory", "particle physics lab")),
    Subject("Space", "🚀", 3, 2,
            "Space missions come up in Prelims. Note the agency, rocket and objective.",
            ("galaxy nebula night sky", "rocket launch sky", "milky way stars",
             "telescope observatory night")),
    Subject("Technology", "💡", 2, 2,
            "Note the technology, the Indian mission or scheme linked to it, and its use.",
            ("futuristic technology circuit", "computer chip closeup", "robotics technology",
             "data center servers")),
    Subject("Defence", "🛡️", 2, 1,
            "Note the system name, the developing body (DRDO, BARC) and its purpose.",
            ("aerospace defence jet sky", "naval ship ocean", "radar antenna sky",
             "military aircraft flying")),
)

SUBJECT_NAMES: tuple[str, ...] = tuple(s.name for s in SUBJECTS)
SUBJECT_BY_NAME: dict[str, Subject] = {s.name: s for s in SUBJECTS}
SUBJECT_ORDER: dict[str, int] = {s.name: i for i, s in enumerate(SUBJECTS, start=1)}

# Old / alternative names -> the subject they now belong to. Keeps old Gemini output,
# old Firestore days and feed hints working while the app shows one ring per subject.
_ALIASES = {
    "physics": "Science", "chemistry": "Science", "general science": "Science",
    "physics & chemistry": "Science", "science & technology": "Science",
    "health": "Biology", "biology & health": "Biology",
    "defence & nuclear": "Defence", "defense": "Defence",
    "environment & climate": "Environment", "climate": "Environment", "ecology": "Environment",
    "technology & ai": "Technology", "tech": "Technology",
    "indian polity": "Polity", "polity & governance": "Polity", "governance": "Polity",
    "modern history": "History", "indian history": "History",
    "economics": "Economy", "indian economy": "Economy",
}


def canonical_subject(raw: object, default: str | None = None) -> str | None:
    """Map any subject-ish string to one of SUBJECT_NAMES (or `default` if unknown)."""
    if not isinstance(raw, str):
        return default
    key = raw.strip().lower()
    for name in SUBJECT_NAMES:
        if name.lower() == key:
            return name
    return _ALIASES.get(key, default)


def quotas(per_subject: int = 0) -> dict[str, int]:
    """Daily quota per subject. per_subject > 0 overrides every subject (env FACTS_PER_SUBJECT)."""
    return {s.name: (per_subject if per_subject > 0 else s.quota) for s in SUBJECTS}


def news_caps(per_subject: int = 0) -> dict[str, int]:
    q = quotas(per_subject)
    return {s.name: min(s.news_max, q[s.name]) for s in SUBJECTS}
