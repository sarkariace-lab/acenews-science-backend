# Firestore Data Schema — Science Facts Backend (schema v3)

## Collection

`science_facts` (set via env var `FIRESTORE_COLLECTION=science_facts`)

---

## Day Document

**Document ID:** `YYYY-MM-DD` (e.g. `2026-11-25`)

| Field            | Type               | Description                                                        |
|------------------|--------------------|--------------------------------------------------------------------|
| `date`           | string             | ISO date string, e.g. `"2026-11-25"`                               |
| `generated_at`   | timestamp/datetime | UTC datetime when the run completed                                |
| `status`         | string             | Always `"published"`                                               |
| `count`          | integer            | Number of fact objects in `facts` (about 27 on a normal day)       |
| `facts`          | array              | All fact objects, **already grouped by subject in ring order**     |
| `subjects`       | array              | **One entry per story ring** (see below). Use this for the ring row |
| `schema_version` | integer            | `3`                                                                |
| `is_active`      | boolean            | Legacy flag, always `true`, kept for older app versions            |

A day document is well below Firestore's 1 MB limit (about 30 KB).

---

## Subject Entry (inside `subjects` array) — one story ring each

| Field         | Type           | Description                                                           |
|---------------|----------------|-----------------------------------------------------------------------|
| `name`        | string         | One of the 10 subjects below. **Unique** inside the array             |
| `emoji`       | string         | Ring badge, e.g. `"🏛️"`                                               |
| `order`       | integer        | 1–10, ring order in the app                                           |
| `count`       | integer        | How many stories that ring contains                                   |
| `cover_url`   | string \| null | Portrait image of the subject's first story, for the ring avatar      |
| `cover_color` | string \| null | Average colour of that image (use as ring placeholder while loading)  |

Only subjects that have at least one story today are listed.

### Subjects (default daily quota)

| Subject       | Facts/day | Subject     | Facts/day |
|---------------|-----------|-------------|-----------|
| `Polity`      | 3         | `Biology`   | 3         |
| `History`     | 3         | `Science`   | 2 (Physics + Chemistry) |
| `Geography`   | 3         | `Space`     | 3         |
| `Economy`     | 3         | `Technology`| 2         |
| `Environment` | 3         | `Defence`   | 2         |

Quotas live in `factbot/subjects.py`. `FACTS_PER_SUBJECT=N` forces N for every subject.

---

## Fact Object (inside `facts` array)

| Field                 | Type            | Constraints                                                         |
|-----------------------|-----------------|---------------------------------------------------------------------|
| `id`                  | string          | `"SF-YYYYMMDD-N"` e.g. `"SF-20261125-1"`, N = global position       |
| `order`               | integer         | 1..count, global display order (subjects grouped, in ring order)    |
| `subject_order`       | integer         | 1..k, position **inside its subject** (story 1 of 3 in the ring)    |
| `title`               | string          | Max **60 chars**                                                    |
| `fact`                | string          | 30-150 chars, 1-2 **complete** sentences, never cut off, no `…`; readable without opening `source_url` |
| `why_it_matters`      | string          | Max **90 chars**, exam angle                                        |
| `subject`             | string          | One of the 10 subjects above                                        |
| `exam_tags`           | list of strings | 1–4 short terms for exam preparation                                |
| `source_name`         | string          | e.g. `"The Hindu"`, `"PIB"`, or `"Wikipedia"` for reference topics  |
| `source_url`          | string          | Direct URL to the source article / Wikipedia page                   |
| `source_published_at` | string \| null  | ISO 8601 datetime of the news article; `null` for reference topics  |
| `image`               | dict \| null    | Optional Pexels image (see below)                                   |
| `hi`                  | dict \| null    | Optional Hindi translation, written by another job (see below)      |

Facts with `source_name = "Wikipedia"` are static exam topics (Polity, History, Geography ...).
Their text is rewritten, but Wikipedia content is CC BY-SA: show the source name/link in the app
(for example under the story: "Source: Wikipedia").

### What changed from schema v2

| Old (v2)                                   | New (v3)                                                            |
|--------------------------------------------|---------------------------------------------------------------------|
| 5 facts per day, each with its own subject | ~27 facts, grouped by subject; `subjects[]` gives one entry per ring |
| subjects `Physics`, `Chemistry`, `Health`  | merged: `Physics`/`Chemistry` → `Science`, `Health` → `Biology`      |
| no `Polity`, `History`, `Geography`, `Economy` | added                                                           |
| –                                          | new fields `subject_order`, `subjects[]`, `schema_version: 3`       |

Older day documents (`schema_version` missing or 2) keep their old subject names. The app should
map `Physics`/`Chemistry` to `Science` and `Health` to `Biology` when it reads them.

---

## Image Object (`image` field — optional)

| Field         | Type   | Description                              |
|---------------|--------|------------------------------------------|
| `url`         | string | Full-size Pexels photo URL               |
| `thumb_url`   | string | Portrait thumbnail URL from Pexels       |
| `avg_color`   | string | Hex average color, e.g. `"#3a7bd5"`     |
| `credit_name` | string | Photographer's display name on Pexels   |
| `credit_url`  | string | Photographer's Pexels profile URL        |
| `provider`    | string | Always `"pexels"`                        |
| `query`       | string | The search query used to find this image |

---

## Hindi Translation Object (`hi` field — optional)

| Field            | Type   | Description                          |
|------------------|--------|--------------------------------------|
| `title`          | string | Hindi translation of `title`         |
| `fact`           | string | Hindi translation of `fact`          |
| `why_it_matters` | string | Hindi translation of `why_it_matters`|

---

## Publication State Document

After a successful nightly run the pipeline writes:

**Collection:** `_publication_state`
**Document ID:** `science_nightly`

Fields: `day`, `published_at`, `count`, `subjects` (list of subject names), `status`.

> [!CAUTION]
> **Never touch** these Firestore paths:
> - `current_affairs` collection
> - `_translation_cache` collection
> - `_translation_failures` collection
> - `_publication_state/nightly` document

---

## Deduplication

- News: articles whose `source_url` appeared in any fact published in the last **30 days** are skipped.
- Reference topics (Wikipedia): topics not used in the last 30 days come first. If a subject's topic
  bank is exhausted, the oldest topics are reused rather than leaving the ring empty.
- Day documents older than **60 days** are deleted after each successful run.
