# Project Plan — Science Facts Backend

## What Exists

| File | Purpose |
|------|---------|
| `main.py` | CLI entry point (`--dry-run`, `--force`, `--check-sources`, `--date`) |
| `factbot/config.py` | `Settings` dataclass + `load_settings()` from env vars |
| `factbot/sources.py` | RSS fetch, `Article` dataclass, `parse_feed`, `fetch_all`, `fetch_body` |
| `factbot/ranker.py` | `score_article`, `select_top`, `Candidate` dataclass, `KEYWORDS` |
| `factbot/ai.py` | `call_gemini`, `enrich`, `fallback_fact` — produces AI-enriched cards |
| `factbot/pipeline.py` | `build_payload` (pure fn) + `run` (fetch→rank→enrich→store) |
| `factbot/store.py` | `MemoryStore` (tests) + `FirestoreStore` (production) |
| `tests/test_pipeline.py` | Existing unit tests |
| `sources.json` | RSS feed list with weights |
| `requirements.txt` | Python dependencies |

### Legacy Field Names (before this sprint)
The old `build_payload` output used: `headline`, `exam_angle`, `key_terms`, `category`, `published`.  
The old day-doc used `is_active` instead of `status: "published"`.  
Deduplication window was **7 days**; now **30 days**.

---

## What Changes (This Sprint)

### Schema Alignment
Rename fields to match what the Flutter/Firebase app reads:

| Old field      | New field           | Notes                      |
|----------------|---------------------|----------------------------|
| `headline`     | `title`             | Max 60 chars (was 70)      |
| `fact`         | `fact`              | Max 150 chars (was 280)    |
| `exam_angle`   | `why_it_matters`    | Max 90 chars (was 160)     |
| `key_terms`    | `exam_tags`         | Same concept               |
| `category`     | `subject`           | Enum values changed        |
| `published`    | `source_published_at` | ISO string, not datetime |
| `is_active: True` | `status: "published"` | String status        |
| *(missing)*    | `id`                | `"SF-YYYYMMDD-N"`          |
| *(missing)*    | `image`             | Pexels image dict          |

### New Files
- `factbot/images.py` — Pexels API integration
- `docs/SCHEMA.md` — this sprint's data contract
- `docs/PLAN.md` — this file
- `.gitignore` — standard Python + secrets exclusions
- `.github/workflows/nightly.yml` — GitHub Actions workflow
- `README.md` — project documentation

### Modified Files
- `factbot/ai.py` — new PROMPT, new field names, subject mapping
- `factbot/pipeline.py` — new field names, `id`, `status`, images, cleanup, pub-state
- `factbot/store.py` — `cleanup_old_docs`, `write_publication_state`
- `factbot/config.py` — add `pexels_api_key`, `dedupe_days=30`
- `factbot/ranker.py` — dedupe via `config.dedupe_days` (no code change needed; pipeline passes the value)
- `requirements.txt` — add `lxml>=5.0`
- `tests/test_pipeline.py` — new tests for schema, lengths, dedupe, cleanup

---

## GitHub Actions Setup

The nightly workflow (`.github/workflows/nightly.yml`) runs at 18:30 UTC and 19:30 UTC (midnight IST ± 30 min). It:
1. Checks out code
2. Installs Python 3.12 + pip-cached dependencies
3. Runs `pytest -q tests/`
4. Runs `python main.py` (with `--force` / `--date` if the manual trigger sets them)

Required GitHub Secrets:
- `FIREBASE_SERVICE_ACCOUNT` — service account JSON as a string
- `GEMINI_API_KEY`
- `PEXELS_API_KEY`

The workflow hard-codes `FIRESTORE_COLLECTION=science_facts` so the app always reads the right collection regardless of local env defaults.

---

## Important Rules

> [!CAUTION]
> Never write to: `current_affairs`, `_translation_cache`, `_translation_failures`, `_publication_state/nightly`

> [!NOTE]
> The `factbot/factbot/` nested duplicate directory is ignored; all work is in the top-level `factbot/` package.

> [!TIP]
> Use `--dry-run` for local testing. It uses `MemoryStore` and prints JSON without touching Firestore.
