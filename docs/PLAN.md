# Project Plan — Facts Backend

## Status: subject-wise story section (schema v3) — implemented

Goal: one story ring per exam subject (Polity, History, Geography, Economy, Environment, Biology,
Science, Space, Technology, Defence), filled every night from the internet and published to Firestore.

## Files

| File | Purpose |
|------|---------|
| `main.py` | CLI (`--preview`, `--dry-run`, `--force`, `--date`, `--check-sources`, `--check-topics`) |
| `factbot/subjects.py` | The 10 subjects: ring order, emoji, daily quota, news cap, hint, image queries, legacy-name mapping |
| `factbot/config.py` | `Settings`, `load_settings()`, `load_sources()` (merges `sources.json` + `sources_subjects.json`) |
| `factbot/sources.py` | RSS fetch/parse, `Article` (now with `subject`, `evergreen`), `fetch_body` |
| `factbot/evergreen.py` | Wikipedia topic summaries + "on this day" (History), topic rotation, `--check-topics` |
| `factbot/preview.py` | Readable text view of a day's cards for `--preview`, plus the complete-fact check count |
| `factbot/ranker.py` | Keyword scoring per subject, `select_by_subject` (quota + spares, news cap) |
| `factbot/ai.py` | Gemini in batches of 9, model fallback chain, rule-based fallback cards |
| `factbot/images.py` | Pexels fetcher |
| `factbot/pipeline.py` | `build_payload` (pure) + `run` (fetch → select → enrich → images → save) |
| `factbot/store.py` | `MemoryStore` (tests) + `FirestoreStore` (production) |
| `topics.json` | Evergreen topic bank (Wikipedia titles per subject) |
| `sources_subjects.json` | Extra news feeds with subject hints (verify with `--check-sources`) |
| `tests/` | Offline unit tests (`test_pipeline.py`, `test_evergreen.py`, `test_quality.py`) |
| `.github/workflows/nightly.yml` | 00:00 IST schedule + manual run |
| `docs/SCHEMA.md`, `docs/APP_CHANGES.md` | Data contract and Android changes |

## Design decisions

- **Evergreen topics** because RSS has little Polity/History/Geography daily. News is preferred when it is
  relevant (capped per subject); evergreen fills the rest, so no ring is ever empty.
- **`subjects[]` in the day document** so the app draws rings directly and never shows duplicates.
- **Legacy subjects merged** (`Physics`/`Chemistry` → `Science`, `Health` → `Biology`) to keep 10 rings.
- **Quota enforced on the final subject**, so even if the AI re-labels a story, no ring exceeds its quota.
- **Spares** (`spares=1`): one extra candidate per subject covers articles the AI skips.
- **Failures degrade, never abort**: bad feed, missing Wikipedia page, Gemini outage, Pexels error — the
  day is still published as long as at least 12 facts exist.

## Known limits / next steps

- Topic bank lasts roughly 3–6 weeks per subject before old topics are reused. Add titles to `topics.json` to stretch it.
- `sources_subjects.json` feed URLs and the Wikipedia titles in `topics.json` could not be tested from the
  build environment (no network). Run `--check-sources` and `--check-topics` once.
- Hindi translations (`hi` field) are not produced by this job.
- Gemini model names in `factbot/ai.py` (`MODEL_FALLBACKS`) should be reviewed now and then.

## Important Rules

> [!CAUTION]
> Never write to: `current_affairs`, `_translation_cache`, `_translation_failures`, `_publication_state/nightly`

> [!TIP]
> Use `--dry-run` for local testing. It uses `MemoryStore` and prints JSON without touching Firestore.
