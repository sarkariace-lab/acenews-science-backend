"""Readable plain-text view of a day's facts (`python main.py --preview`).

JSON is hard to judge by eye. This prints every card the way a reader sees it in the app,
grouped by subject, so you can check "is each card complete and useful?" before pushing.
"""
from __future__ import annotations

import textwrap

from .ai import card_ok
from .subjects import SUBJECT_NAMES

WIDTH = 92


def _wrap(prefix: str, text: str) -> str:
    return textwrap.fill(text, width=WIDTH, initial_indent=prefix, subsequent_indent=" " * len(prefix))


def format_preview(payload: dict) -> str:
    facts = payload.get("facts", [])
    by_subject: dict[str, list[dict]] = {}
    for fact in facts:
        by_subject.setdefault(fact.get("subject", "?"), []).append(fact)

    lines = [
        "=" * WIDTH,
        f"AceNews facts for {payload.get('date')}  -  {len(facts)} cards in {len(by_subject)} subjects",
        "=" * WIDTH,
    ]
    for ring in payload.get("subjects", []):
        group = by_subject.get(ring["name"], [])
        lines += ["", f"{ring.get('emoji', '')} {ring['name'].upper()}  ({len(group)} cards)", "-" * WIDTH]
        for i, fact in enumerate(group, start=1):
            lines.append(_wrap(f"{i}. ", fact.get("title", "")))
            lines.append(_wrap("   FACT : ", fact.get("fact", "")))
            lines.append(_wrap("   EXAM : ", fact.get("why_it_matters") or ""))
            if fact.get("exam_tags"):
                lines.append(f"   TAGS : {', '.join(fact['exam_tags'])}")
            lines.append(f"   FROM : {fact.get('source_name', '')}   (reader never needs this link)")
            lines.append("")

    missing = [name for name in SUBJECT_NAMES if name not in by_subject]
    complete = sum(1 for f in facts if card_ok(f))
    lines += [
        "=" * WIDTH,
        f"Complete-fact check : {complete}/{len(facts)} cards passed",
        f"Missing subjects    : {', '.join(missing) if missing else 'none - all rings have cards'}",
        "=" * WIDTH,
    ]
    return "\n".join(lines)
