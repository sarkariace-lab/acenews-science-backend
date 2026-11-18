# AceNews Science Facts Backend (`acenews-science-backend`)

Automated nightly pipeline that curates the 5 most exam-relevant science & technology facts every night at 00:00 IST for Indian competitive exam aspirants (UPSC CSE, State PSC, SSC, Banking, Railways, Defence). Facts are summarized, enriched with high-quality portrait background images from Pexels, and published to Cloud Firestore for presentation in the AceNews Android app as Instagram-style stories.

---

## What It Does

1. **Fetches RSS Feeds**: Scrapes verified sources (`sources.json`) including PIB (Press Information Bureau), The Hindu Science, Down To Earth, NASA, ScienceDaily, and Phys.org.
2. **Excludes Duplicates**: Filters out articles seen in the last 30 days to keep stories completely fresh.
3. **Ranks by Exam Relevance**: Prioritizes key science disciplines (Space, Physics, Chemistry, Biology, Environment, Health, Technology, Defence) with weight bonuses for Indian scientific organizations (ISRO, DRDO, CSIR, ICMR, etc.).
4. **AI Summarization & Fallback**:
   - Primary: Gemini API crafts crisp, strictly factual cards (Title ≤ 60 chars, Fact ≤ 150 chars, Why It Matters ≤ 90 chars, Exam Tags).
   - Fallback: If Gemini is unavailable, rate-limited, or fails, rule-based extraction ensures 5 cards are always delivered.
5. **Portrait Stock Imagery**: Fetches relevant portrait background images using the Pexels API.
6. **Firestore Publishing**: Writes the single day document to `science_facts/YYYY-MM-DD` and cleans up documents older than 60 days.

---

## Local Development & Commands

```bash
# Set up Python environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run tests
pytest -q

# Test RSS feed sources
python main.py --check-sources

# Dry run (builds cards and prints JSON to stdout without modifying Firestore)
python main.py --dry-run

# Run for a specific date (dry-run)
python main.py --dry-run --date 2026-11-18

# Production run (writes to Firestore)
python main.py

# Force rebuild today even if already published
python main.py --force
```

---

## Required GitHub Repository Secrets

Add these secrets under your GitHub repository:  
**Settings** → **Secrets and variables** → **Actions** → **New repository secret**

| Secret Name | Purpose | Where to Get It |
|---|---|---|
| `FIREBASE_SERVICE_ACCOUNT` | Full JSON credentials of Firebase Admin service account | Firebase Console → Project Settings → Service accounts → Generate new private key. Paste the entire JSON file contents. |
| `GEMINI_API_KEY` | Google Gemini API key for AI summarization | [Google AI Studio](https://aistudio.google.com/) → Get API key. |
| `PEXELS_API_KEY` | Pexels REST API key for portrait stock photos | [Pexels API Portal](https://www.pexels.com/api/) → Request an API Key. |

> [!NOTE]
> The workflow sets `FIRESTORE_COLLECTION=science_facts` automatically as an environment variable in `.github/workflows/nightly.yml`.

---

## How to Run Manually

1. Go to the repository on GitHub.
2. Navigate to the **Actions** tab.
3. Click on the **Nightly Science Facts Pipeline** workflow in the left sidebar.
4. Click **Run workflow** dropdown on the right:
   - Check **Force rebuild** if today's document was already generated and you wish to regenerate it.
   - Enter a date in `YYYY-MM-DD` format if you wish to generate facts for a past or specific date.
5. Click the green **Run workflow** button.

---

## How to Monitor and See Failures

1. In the **Actions** tab, failed workflow runs are marked with a red ❌ icon.
2. Click the failed run and open the `publish-science-facts` job to inspect stdout and stderr logs.
3. `main.py` exits with non-zero code `1` when fewer than 3 facts are available or a fatal network error occurs, triggering an automated email notification from GitHub Actions to the repository owner.

---

## Changing the Schedule

GitHub Actions cron triggers use standard **UTC** time.

- Indian Standard Time (IST) is **UTC + 05:30**.
- Midnight IST (`00:00 IST`) corresponds to **`18:30 UTC`** on the previous calendar day.
- In `.github/workflows/nightly.yml`:
  ```yaml
  schedule:
    - cron: "30 18 * * *"  # 00:00 IST
    - cron: "30 19 * * *"  # 01:00 IST (backup run, idempotent)
  ```
> [!IMPORTANT]
> GitHub Actions scheduled jobs can experience queuing delays during peak hours (usually between 3 to 15 minutes). The app's repository is designed to fall back gracefully to the most recent published document if today's document has not landed yet.
