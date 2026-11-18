# Firestore Data Schema — Science Facts Backend

## Collection

`science_facts` (set via env var `FIRESTORE_COLLECTION=science_facts`)

---

## Day Document

**Document ID:** `YYYY-MM-DD` (e.g. `2026-11-18`)

| Field          | Type               | Description                              |
|----------------|--------------------|------------------------------------------|
| `date`         | string             | ISO date string, e.g. `"2026-11-18"`    |
| `generated_at` | timestamp/datetime | UTC datetime when the run completed      |
| `status`       | string             | Always `"published"`                     |
| `count`        | integer            | Number of fact objects in `facts` array  |
| `facts`        | array              | Array of exactly 5 fact objects          |

---

## Fact Object (inside `facts` array)

| Field               | Type            | Constraints                                                             |
|---------------------|-----------------|-------------------------------------------------------------------------|
| `id`                | string          | `"SF-YYYYMMDD-N"` e.g. `"SF-20261118-1"`                               |
| `order`             | integer         | 1–5, the display order                                                  |
| `title`             | string          | Max **60 chars**                                                        |
| `fact`              | string          | Max **150 chars**, two short sentences max                              |
| `why_it_matters`    | string          | Max **90 chars**, exam angle (institution, scheme, link to syllabus)    |
| `subject`           | string          | One of the 8 allowed values (see below)                                 |
| `exam_tags`         | list of strings | 2–4 short terms relevant for exam preparation                           |
| `source_name`       | string          | Name of the RSS source, e.g. `"PIB"`, `"The Hindu Science"`            |
| `source_url`        | string          | Direct URL to the source article                                        |
| `source_published_at` | string \| null | ISO 8601 datetime string of original publication, or `null`           |
| `image`             | dict \| null    | Optional Pexels image (see below)                                       |
| `hi`                | dict \| null    | Optional Hindi translation (see below)                                  |

### Allowed `subject` Values

```
Space | Physics | Chemistry | Biology | Environment | Health | Technology | Defence
```

### Category → Subject Mapping (from AI output)

| AI category          | subject value          |
|----------------------|------------------------|
| `Space`              | `Space`                |
| `Defence & Nuclear`  | `Defence`              |
| `Biology & Health`   | `Biology` or `Health`  |
| `Environment & Climate` | `Environment`       |
| `Technology & AI`    | `Technology`           |
| `Physics & Chemistry` | `Physics` or `Chemistry` |
| `General Science`    | `Biology`              |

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

Fields are flexible but must include at minimum the run timestamp and day.

> [!CAUTION]
> **Never touch** these Firestore paths:
> - `current_affairs` collection
> - `_translation_cache` collection
> - `_translation_failures` collection
> - `_publication_state/nightly` document

---

## Deduplication

- Articles whose `source_url` appeared in any fact published in the last **30 days** are skipped.
- Day documents older than **60 days** are deleted after each successful run.
