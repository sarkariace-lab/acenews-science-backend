"""Only on this branch: the first texts of 28 December, read once more by the models. Writes nothing."""
import json, logging, os, sys, time
from functools import partial
import requests
from acenews import editor as E
from factbot import ai, guarded as G, proofread as P
from factbot.config import load_settings, load_sources
from factbot.sources import fetch_all
sys.path.insert(0, "tests")
from test_proofread import SOURCE, WRONG

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
settings = load_settings()
cards = json.load(open("try_cards.json"))
names = {c["source_name"] for c in cards}
_, _, configs, sources, crawl = G.prepare(settings, None, "2026-12-28", load_sources())
found = {a.link: a for a in fetch_all([s for s in sources if s["name"] in names], crawl, 20, 6)}
texts = []
from collections import Counter
lost = Counter()
for c in cards:
    a = found.get(c["source_url"])
    texts.append(G.source_of(a, G.article_text(a, crawl, configs, lost)) if a else G.source_again(c, crawl, configs))
    print(c["order"], c["source_name"], "feed" if a else "-", len(texts[-1]["text"] or ""))
cards.append({**WRONG, "order": 99, "subject": "Biology"})
texts.append({"text": SOURCE, "guard": E.Guard("Boy from Rampur tests negative for river virus", SOURCE), "published": "2026-12-28T04:28:43+00:00"})
ai.MODEL_FALLBACKS[:] = [ai.CAREFUL]          # the light models have work to do tonight
settings = settings.__class__(**{**settings.__dict__, "gemini_model": ai.CAREFUL})
G.BUSY_WAITS = ()
for name in os.environ["TRY_MODELS"].split():
    ai._refused.clear()
    for other in (ai.RESERVE, ai.CAREFUL):
        ai._refused[other] = 0 if other == name else 9
    ai._working = None
    ai.MODEL_FALLBACKS[:] = [name] if name not in (ai.RESERVE, ai.CAREFUL) else [ai.CAREFUL]
    settings = settings.__class__(**{**settings.__dict__, "gemini_model": ai.MODEL_FALLBACKS[0]})
    began = time.time()
    with requests.Session() as t:
        real = ai._ask_reserve
        if name != ai.RESERVE:
            ai._ask_reserve = lambda *a: None
        new = P.compare(cards, texts, partial(G.generate, settings, t, careful=True))
        ai._ask_reserve = real
    print("=====", name, round(time.time() - began), "seconds")
    for a, b in zip(cards, new):
        print("RESULT", json.dumps({"model": name, "order": a["order"], "new": b and {k: b[k] for k in P.SIZES},
                                    "changed": bool(b) and any((a.get(k) or None) != b[k] for k in P.SIZES)}, ensure_ascii=False))
