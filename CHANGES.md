# Nightly Science and subject stories

## Every story is compared with its source (28 December 2026)

On 28 December a story said the opposite of its source: a negative virus test had become a positive one, and the minister who announced it had become the patient. Stories are written from a list of short facts, so that no sentence of the source is copied, and such a list loses who did what.

factbot/proofread.py now takes the last look. A model gets the source next to the story, names the subject and the words that prove the fact, corrects what is wrong or unclear, and answers with the whole story. Local checks then look at the answer: the proof has to be in the source, numbers and names too, the reader has to learn the name of the subject, the text must not be copied, and it has to fit the card. An answer that fails goes back with the reason. Only a story that is known to be wrong and could not be corrected is taken out; spare stories take its place. Without any answer the story stays as it was.

The light models read twice, they answer in seconds. What is still open goes to better readers: gemini-3.8-flash (20 free answers a day, which the other steps no longer use up), then gemma-4-31b-it, which needs a minute or two. After 95 minutes of a run nothing more is asked, so that a day that is ready is published before the job is stopped.

Two old checks had made stories vague. The title of a Wikipedia article counted as a headline that must not be repeated, so the story could not say its subject and spoke of "this organization". And five equal words in a row were refused, which "was established on 28 January 1950" already is. factbot/wording.py has a rule for stories of one sentence: names, numbers, dates and small words do not count, eight equal words in a row do. Wikipedia lets everybody use its text when its name is shown, so more is allowed there.

A published day can be compared again: Run workflow, tick check_texts (with dry_run nothing is written). Corrections by hand go into plans/YYYY-MM-DD.json, for example {"7": {"title": "...", "fact": "...", "why_it_matters": "..."}, "16": {"drop": "the reason"}}, and are published with clips_only. The number is the order of the story.

## Clips that fit the story (28 December 2026)

The app in the Play Store (1.11 and older) cannot be told which clip to play. It searches Pexels itself with the words in image.query, asks Pixabay when Pexels refuses, and takes clip number hash(story ID) % how many it got. Until now image.query was empty, so it searched for the name of the subject, and "Polity" brought foreign ballot boxes.

factbot/clips.py makes the same searches in the nightly job. Gemini names up to three searches per story, sees the first pictures of the best clips of every search on both sites and says which fit. The story then gets an ID that leads the app to exactly that clip, for example SF-20261226-8-1. No new app version is needed. Pexels allows 200 searches an hour for all phones together, so a pair that also fits on Pixabay is preferred.

Order of choice: a clip about the story, then a clip of the subject that was looked at by eye (factbot/fields.py), then only good search words. No clip comes twice within 30 days if another one fits. Clips with toys or posing people are left out, and clips from other countries come last, unless the story is about them.

Real recordings come from Wikimedia Commons: first the videos of the Wikipedia article, then a search. Only public domain, CC0, CC BY, CC BY-SA and GODL-India are taken, never files with an open licence question, and the credit is stored with them. They are in the field video of a story. The app of today has no code to play them, a later version can.

If all Gemini models have used up their free requests, gemma-4-31b-it answers. It is slow, so it gets at most 75 minutes of a run.

One run can renew the clips of a published day without touching its texts: Run workflow, tick clips_only. The old version is kept with the run for 30 days (artifact day-before). check_clips plays the part of the app and shows which clip it gets for each story. A plans/YYYY-MM-DD.json with clips chosen by hand comes first.

## Before that

The scheduled job now reads feeds and Wikipedia via acenews/fetch.py. It checks Firestore takedowns and source modes, extracts atomic facts in batches through the existing Gemini transport, and writes from those facts alone. Failed cards are omitted. If too few pass, the last published day remains visible. The production job no longer calls the old extractive fallback or static exam hints. The older preview helpers in factbot/ai.py are retained for backwards-compatible offline tests only. No fallback-only card can pass the Firestore writer.

The policy modules in acenews/ are shared snapshots from the news backend. Use ACENEWS_POLICY as a JSON object to override thresholds, regex lists, category queries and sources by exact name. Each source supports blocked, fetch_mode (full_text, rss_summary or disabled), base_url and url. Set CONTACT_EMAIL to the monitored AceNews address. The workflow uses the existing public support inbox when the variable is absent. Keep FIREBASE_SERVICE_ACCOUNT, GEMINI_API_KEY and optional PEXELS_API_KEY in server secrets. Missing media credentials give an original category card, missing model access prevents publication.

The pictures and clips have creator and Pexels links. Preserve visible clickable credits in the client per https://help.pexels.com/hc/en-us/articles/900005852323-How-do-I-get-unlimited-requests. The existing app can independently request videos and images. Those requests are outside the publisher.

Run python -m pytest -q, then python main.py --preview with credentials for a no-write preview. Existing days require SCIENCE_BACKUP set to a secure durable export path for a forced overwrite. Automatic age-based deletion is disabled. Use the news repository takedown CLI to block a source or link across both feeds. Review output manually before monetisation.
