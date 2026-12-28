"""Only on this branch: which clips do the models choose for the corrected stories of 28 December? Writes nothing."""
import json, logging, time
from functools import partial
import requests
from factbot import ai, clips as K, guarded as G
from factbot.config import load_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
settings = load_settings()
cards = json.load(open("try_cards_now.json"))
day = {"date": "2026-12-28", "facts": [{**c, "id": "x", "quality_report": {"passed": True}} for c in cards], "subjects": []}
ai.MODEL_FALLBACKS[:] = [ai.CAREFUL]          # the light models have work to do tonight
settings = settings.__class__(**{**settings.__dict__, "gemini_model": ai.CAREFUL})
G.BUSY_WAITS = ()
sites = K.Sites(settings.pexels_api_key, settings.pixabay_api_key)
sites.waited = K.PATIENCE                      # no waiting for Commons here
real_judge = K.judge
def judge(cards, options, sites, ask, look):
    fits = real_judge(cards, options, sites, ask, look)
    for i, c in enumerate(cards):
        o, f = options.get(i), fits.get(i)
        if o:
            print("SEEN", json.dumps({"order": c["order"], "pexels": [[q, p, sites.pexels(q)[p].uid, (q, p) in (f.pexels if f else [])] for q, p in o.pexels],
                                      "pixabay": [[q, p, sites.pixabay(q)[p].uid, (q, p) in (f.pixabay if f else [])] for q, p in o.pixabay],
                                      "answered": bool(f)}))
    return fits
K.judge = judge
began = time.time()
with requests.Session() as t:
    K.attach(day, sites, partial(G.generate, settings, t, careful=True))
print("=====", round(time.time() - began), "seconds")
for c in day["facts"]:
    q = c["image"].get("query"); a, b = sites.pexels(q), sites.pixabay(q)
    x = a[K.app_index(c["id"], len(a))] if a else None; y = b[K.app_index(c["id"], len(b))] if b else None
    print("RESULT", json.dumps({"order": c["order"], "title": c["title"], "query": q, "pexels": x and [x.uid, x.poster, x.words[:80]],
                                "pixabay": y and [y.uid, y.poster, y.words[:80]]}, ensure_ascii=False))
