"""Only on this branch: which clips do the models choose for the corrected stories of 28 December? Writes nothing."""
import copy, json, logging, time
from functools import partial
import requests
from factbot import ai, clips as K, guarded as G
from factbot.config import load_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
settings = load_settings()
cards = json.load(open("try_cards_now.json"))
first = {"date": "2026-12-28", "facts": [{**c, "id": "x", "quality_report": {"passed": True}} for c in cards], "subjects": []}
sites = K.Sites(settings.pexels_api_key, settings.pixabay_api_key)
sites.waited = K.PATIENCE                      # no waiting for Commons here
pictures = {}
def look(clip):
    if clip.uid not in pictures:
        pictures[clip.uid] = K.small_picture(clip)
    return pictures[clip.uid]
ideas = {}
real_ideas, real_judge = K.ideas, K.judge
def one_set(cards, ask):
    if not ideas:
        ideas.update(real_ideas(cards, ask))
    return ideas
def judge(cards, options, sites, ask, look):
    fits = real_judge(cards, options, sites, ask, look)
    for i, c in enumerate(cards):
        o, f = options.get(i), fits.get(i)
        if o:
            print("SEEN", json.dumps({"order": c["order"], "answered": bool(f),
                "pexels": [[q, p, sites.pexels(q)[p].uid, bool(f) and (q, p) in f.pexels] for q, p in o.pexels],
                "pixabay": [[q, p, sites.pixabay(q)[p].uid, bool(f) and (q, p) in f.pixabay] for q, p in o.pixabay],
                "best": f and f.pexels[:2]}))
    return fits
K.ideas, K.judge = one_set, judge
ai._refused[ai.CAREFUL] = 9
ai.MODEL_FALLBACKS[:] = [ai.CAREFUL]          # the light models have work to do tonight
settings = settings.__class__(**{**settings.__dict__, "gemini_model": ai.CAREFUL})
with requests.Session() as t:
    ask = partial(G.generate, settings, t)
    for name, a in (("reserve", partial(ask, careful=True)),):
        day, began = copy.deepcopy(first), time.time()
        print("MODEL", name)
        K.attach(day, sites, a, look)
        print("=====", name, round(time.time() - began), "seconds")
        for c in day["facts"]:
            q = c["image"].get("query"); x, y = sites.pexels(q), sites.pixabay(q)
            x = x[K.app_index(c["id"], len(x))] if x else None; y = y[K.app_index(c["id"], len(y))] if y else None
            print("RESULT", json.dumps({"model": name, "order": c["order"], "title": c["title"], "query": q, "pexels": x and [x.uid, x.poster, x.words[:80]],
                                        "pixabay": y and [y.uid, y.poster, y.words[:80]]}, ensure_ascii=False))
