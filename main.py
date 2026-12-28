"""Entry point.

  python main.py                  # build today's (IST) facts and save to Firestore
  python main.py --dry-run        # build and print JSON, do not touch Firestore
  python main.py --preview        # same, but prints readable cards grouped by subject (best for review)
  python main.py --force          # rebuild even if today's document already exists
  python main.py --check-sources  # test every RSS feed in sources.json + sources_subjects.json
  python main.py --check-topics   # test every Wikipedia title in topics.json (takes a minute or two)
  python main.py --check-keys     # one small request to Gemini, Pexels and Pixabay: do their keys work?
  python main.py --check-texts    # compares a published day (the newest, or --date) with its sources and corrects it
  python main.py --clips-only     # new clips for the newest published day (or --date), texts stay as they are
  python main.py --check-clips    # searches as the app does: which clip does it play for each story?
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime

from factbot import ai, evergreen, keys, pipeline
from factbot.config import IST, load_settings, load_sources
from factbot.preview import format_preview
from factbot.sources import check_sources, make_session
from factbot.store import FirestoreStore, MemoryStore


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preview", action="store_true",
                        help="dry run that prints readable cards by subject instead of JSON")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--check-sources", action="store_true")
    parser.add_argument("--check-topics", action="store_true")
    parser.add_argument("--check-keys", action="store_true")
    parser.add_argument("--check-texts", action="store_true")
    parser.add_argument("--clips-only", action="store_true")
    parser.add_argument("--check-clips", action="store_true")
    parser.add_argument("--date", help="YYYY-MM-DD (defaults to today in IST)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()

    if args.check_sources:
        check_sources(load_sources(), make_session(), settings.request_timeout)
        return 0

    if args.check_keys:
        return 1 if keys.check(settings) else 0

    if args.check_topics:
        bad = evergreen.check_topics(make_session(), settings.request_timeout)
        return 1 if bad else 0

    if args.check_texts or args.clips_only or args.check_clips:
        store = FirestoreStore(settings.collection)
        day = args.date or store.latest()
        if args.check_texts and not pipeline.check_texts(settings, store, day, save=not args.dry_run):
            return 1
        if not args.clips_only and not args.check_clips:
            return 0
        if args.clips_only:
            payload = pipeline.remake_clips(settings, store, day, save=not args.dry_run)
        else:
            payload = store.load(day)
        if not payload:
            return 1
        pipeline.check_clips(settings, payload)
        return 0

    day = args.date or datetime.now(IST).date().isoformat()
    offline = args.dry_run or args.preview          # --preview never touches Firestore either
    store = MemoryStore() if offline else FirestoreStore(settings.collection)

    result = pipeline.run(settings, store, day, force=args.force)
    if result is None:
        logging.error("run failed: no facts published for %s", day)
        if ai.problem:
            # GitHub shows this line on top of the page of the run.
            print(f"::error title=Gemini refused the request::{ai.problem}")
        return 1  # non-zero exit makes the GitHub Action fail and email you
    if args.preview:
        print(format_preview(result))
    elif args.dry_run:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
