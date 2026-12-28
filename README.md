# AceNews Facts Backend (`acenews-science-backend`)

Automated nightly pipeline that builds the daily **story section** of the AceNews app for Indian
competitive-exam aspirants (UPSC CSE, State PSC, SSC, Banking, Railways, Defence).

Every night at 00:00 IST it publishes about **27 short fact cards in 10 subjects** to Cloud Firestore.
The app shows **one story ring per subject**:

| Ring        | Facts/day | Ring        | Facts/day |
|-------------|-----------|-------------|-----------|
| Polity      | 3         | Biology     | 3         |
| History     | 3         | Science     | 2         |
| Geography   | 3         | Space       | 3         |
| Economy     | 3         | Technology  | 2         |
| Environment | 3         | Defence     | 2         |

---

## What It Does

1. **Fetches news RSS feeds** from `sources.json` and `sources_subjects.json` (PIB, The Hindu, Indian Express
   Explained, Mongabay India, LiveMint, NASA, ScienceDaily, Phys.org ...). A feed can carry a `"subject"` hint.
2. **Adds evergreen topics.** News alone cannot fill Polity, History or Geography every day, so
   `topics.json` holds ~780 hand-picked Wikipedia topics (Fundamental Rights, Battle of Plassey, Western Ghats ...).
   Each night the next unused topics are fetched. History also gets an Indian "on this day" event when one exists.
3. **Ranks news per subject** by keyword evidence (`factbot/ranker.py`), drops junk and general politics noise,
   and fills each subject's quota: best news first (capped), then evergreen topics.
4. **Writes the cards with Gemini** in batches of 9 articles (title ≤ 60, fact ≤ 150, why-it-matters ≤ 90 chars,
   exam tags) from a list of facts of the article, never from its sentences.
5. **Compares each story with its source** (`factbot/proofread.py`): a model that sees both corrects what is wrong
   or unclear, local checks look at names, numbers and copied words, and only what cannot be corrected is dropped.
6. **Chooses a video clip that fits each story** on Pexels and Pixabay and gives the story an ID that leads the
   app to exactly that clip; adds a real recording from Wikimedia Commons when there is one (`factbot/clips.py`).
7. **Publishes** one document `science_facts/YYYY-MM-DD` with `facts[]` and a `subjects[]` ring list.
   Day documents older than 60 days are deleted.
8. **No repeats**: a source URL used in the last 30 days is never used again.

### Every card is complete and self-contained

The reader must learn the fact from the card alone and never open the source link. So before a card is
published it passes one gate (`ai.card_ok`):

- the **fact** is 1-2 whole sentences (30-150 chars) ending with a full stop; it is never cut in the middle
- no `…` / `...` anywhere (fact, title, why-it-matters, tags); half-finished RSS headlines are cleaned
- no page chrome: paywall / login / cookie / "read more" text is thrown away (`sources.is_boilerplate`)
- if the AI card fails the gate, a rule-based card made from whole sentences of the article is used
- if even that is impossible, the article is **dropped** and a spare candidate takes its place
- a long sentence is shortened only at a clause break (`…in 1925.`), never with an ellipsis

If a subject ends with fewer cards than its quota, it is because nothing complete was available. That is
intended: fewer, complete cards beat more, broken ones.

Change quotas, emoji, hints and image queries in `factbot/subjects.py`; add topics in `topics.json`;
tune keywords in `factbot/ranker.py`. Data contract: `docs/SCHEMA.md`. App side: `docs/APP_CHANGES.md`.

---

## Local Development & Commands

```bash
# Set up Python environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run tests (all offline)
python -m pytest -q

# Check that every news feed still works (set "enabled": false for FAIL ones)
python main.py --check-sources

# Check that every Wikipedia title in topics.json exists (takes a minute or two; fix or delete FAIL lines)
python main.py --check-topics

# Preview: builds today's cards and prints them as readable text, grouped by subject (does NOT touch Firestore)
python main.py --preview

# Dry run: same, but prints the raw JSON
python main.py --dry-run

# Dry run for a specific date
python main.py --dry-run --date 2026-11-26

# Production run (writes to Firestore)
python main.py

# Rebuild a day that already exists (needed once after upgrading from the old 5-fact format)
python main.py --force

# Do the keys for Gemini, Pexels and Pixabay work?
python main.py --check-keys

# Compare the stories of a published day (the newest, or --date) with their sources again and correct them;
# with --dry-run it is only shown
python main.py --check-texts --dry-run

# New clips for the newest published day (or --date), its texts stay; with --dry-run nothing is written
python main.py --clips-only

# Which clip does the app play for each story of that day?
python main.py --check-clips
```

Optional environment variables: `GEMINI_API_KEY`, `PEXELS_API_KEY`, `PIXABAY_API_KEY`, `SCIENCE_BACKUP` (file for the
old version of a day before it is changed), `FIREBASE_SERVICE_ACCOUNT` (JSON text) or
`GOOGLE_APPLICATION_CREDENTIALS` (file path), `FIRESTORE_COLLECTION` (default `science_facts`),
`GEMINI_MODEL`, `FACTS_PER_SUBJECT` (force the same number of facts for every subject).

---

## Required GitHub Repository Secrets

**Settings** → **Secrets and variables** → **Actions** → **New repository secret**

| Secret Name | Purpose | Where to Get It |
|---|---|---|
| `FIREBASE_SERVICE_ACCOUNT` | Full JSON credentials of a Firebase Admin service account | Firebase Console → Project Settings → Service accounts → Generate new private key. Paste the entire JSON text. |
| `GEMINI_API_KEY` | Gemini API key for the card text | [Google AI Studio](https://aistudio.google.com/) → Get API key |
| `PEXELS_API_KEY` | Pexels API key for the clips | [Pexels API](https://www.pexels.com/api/) |
| `PIXABAY_API_KEY` | Optional. Makes sure that the clip fits too when the app has to use Pixabay | [Pixabay API](https://pixabay.com/api/docs/) |

The workflow sets `FIRESTORE_COLLECTION=science_facts` itself. Never commit the service-account JSON
(`.gitignore` already excludes the usual file names).

---

## Going Live (first time)

1. `python main.py --check-topics` and `python main.py --check-sources`; fix what fails.
2. `python main.py --preview` and read every card (it must make sense without opening any link).
3. Push to GitHub, add the three secrets.
4. **Actions** → **Nightly Science Facts Pipeline** → **Run workflow** with **Force rebuild** ticked once, so
   today's old-format document is replaced by the new one.
5. From then on it runs by itself every night.

## How to Run Manually

1. Repository → **Actions** tab → **Nightly Science Facts Pipeline**.
2. **Run workflow**: tick **Force rebuild** to regenerate an existing day, and/or enter a date `YYYY-MM-DD`.

## How to Monitor and See Failures

1. In the **Actions** tab a failed run shows a red ❌; open the `publish-science-facts` job for the logs.
2. `main.py` exits with code `1` when fewer than 12 facts could be built, and GitHub then emails the repository owner.
3. Useful log lines: `evergreen <Subject>: n/m topics ready`, `Gemini failed for articles ...`,
   `subject <Name> has no facts today`, `dropped '...': no complete, self-contained fact could be made`.

---

## Changing the Schedule

GitHub cron uses **UTC**. IST is UTC+05:30, so 00:00 IST is `18:30 UTC` of the previous day:

```yaml
schedule:
  - cron: "30 18 * * *"  # 00:00 IST
  - cron: "30 19 * * *"  # 01:00 IST (backup run; does nothing if the day is already published)
```

> [!IMPORTANT]
> Scheduled runs can start 3–15 minutes late, and GitHub switches scheduled workflows off after 60 days
> without repository activity (public repos). The app should fall back to the newest earlier document if today's
> has not landed yet.
