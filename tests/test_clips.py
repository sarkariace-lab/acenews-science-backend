"""The clips behind the stories. The app chooses them itself, so the tests play its part."""
import copy
import json
import re
from pathlib import Path

import pytest

from acenews import media as M
from factbot import clips as K, pipeline
from factbot.config import Settings
from factbot.fields import FIELDS
from factbot.store import FirestoreStore, MemoryStore
from factbot.subjects import SUBJECT_NAMES


# ---- the app, written down a second time from VideoRepository.kt (1.11) ---------------------------

def java_hash(text):
    h = 0
    for char in text:
        h = (h * 31 + ord(char)) % 2 ** 32
    return h - 2 ** 32 if h >= 2 ** 31 else h


def app_choose(items, fact_id):
    return items[(java_hash(fact_id) & 0x7FFFFFFF) % len(items)] if items else None


def app_pexels(body):
    out = []
    for v in body["videos"]:
        if v["duration"] < 5 or v["duration"] > 120:
            continue
        hd720 = hd = sd = None
        for f in v["video_files"]:
            if not f["link"].startswith("https://") or f["file_type"] != "video/mp4":
                continue
            if f["quality"] == "hd" and f["height"] in (720, 1280):
                hd720 = hd720 or f
            elif f["quality"] == "hd":
                hd = hd or f
            else:
                sd = sd or f
        chosen = hd720 or hd or sd
        if chosen:
            out.append((v["id"], chosen["link"]))
    return out


def test_the_hash_is_that_of_java():
    assert java_hash("hello") == 99162322 and java_hash("polygenelubricants") == -2 ** 31
    assert K.app_index("hello", 10) == 2 and K.app_index("polygenelubricants", 7) == 0
    for story_id in ("SF-20261226-1", "SF-20261226-23-69", "hello"):
        for count in range(1, 12):
            assert K.app_index(story_id, count) == (java_hash(story_id) & 0x7FFFFFFF) % count


def test_one_id_leads_to_a_place_in_both_lists():
    for count, other in ((10, 10), (9, 10), (10, 8), (7, 9), (1, 10)):
        for place in range(count):
            for fits in ([0], [3, 4], list(range(other))):
                spare = K.together(place, count, [p for p in fits if p < other], other)
                if spare is None:
                    continue
                story_id = K.leading_id("SF-20261228-4", (place, count), (spare, other))
                assert app_choose(list(range(count)), story_id) == place
                assert app_choose(list(range(other)), story_id) == spare
    # two lists of ten: the app takes the same number in both
    assert K.together(3, 10, [1, 2, 4], 10) is None and K.together(3, 10, [1, 3], 10) == 3
    assert K.together(3, 10, [4, 5], 8) == 5


# ---- a small stock site ---------------------------------------------------------------------------

def video(uid, words, seconds=12, files=None, by="Asha"):
    slug = words.replace(" ", "-")
    return {"id": uid, "duration": seconds, "url": f"https://www.pexels.com/video/{slug}-{uid}/",
            "image": f"https://images.pexels.com/videos/{uid}/pexels-photo-{uid}.jpeg?auto=compress",
            "user": {"name": by, "url": "https://www.pexels.com/@asha"},
            "video_files": files or [
                {"quality": "sd", "file_type": "video/mp4", "height": 640, "width": 360, "link": f"https://videos.pexels.com/{uid}-sd.mp4"},
                {"quality": "hd", "file_type": "video/mp4", "height": 1920, "width": 1080, "link": f"https://videos.pexels.com/{uid}-1080.mp4"},
                {"quality": "hd", "file_type": "video/mp4", "height": 1280, "width": 720, "link": f"https://videos.pexels.com/{uid}-720.mp4"}]}


PEXELS = {
    "whale swimming": {"videos": [
        video(1, "toy whale on a table"), video(2, "whale swimming in the sea"), video(3, "a woman posing"),
        video(4, "too short whale swimming", 3), video(5, "whales swimming from above"), video(6, "empty sea", 130)]},
    "ocean aerial": {"videos": [video(7, "ocean waves aerial"), video(2, "whale swimming in the sea")]},
    "indian flag": {"videos": [video(8, "women smiling"), video(33506101, "indian flag waving"), video(27666180, "indian flag video")]},
    "judge gavel": {"videos": [video(6101365, "a gavel")]},
}
PIXABAY = {"whale swimming": {"hits": [
    {"id": 50 + n, "duration": 9, "tags": tags, "user": "Ravi", "pageURL": "https://pixabay.com/videos/id-1/",
     "videos": {"medium": {"url": f"https://cdn.pixabay.com/{n}.mp4", "thumbnail": "https://cdn.pixabay.com/1.jpg"}}}
    for n, tags in enumerate(["beach, party", "whale, swimming, ocean", "cat"])]}}


class Answer:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return copy.deepcopy(self.data)


class Web:
    """Pexels, Pixabay and Wikimedia, as far as these tests need them."""

    def __init__(self, wiki=None, pexels=PEXELS, pixabay=PIXABAY):
        self.asked, self.wiki, self.stock = [], wiki, {K.PEXELS: pexels, K.PIXABAY: pixabay}

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.asked.append((url, dict(params)))
        if url in self.stock:
            if self.stock[url] is None:
                return Answer({}, 429)
            query = params.get("query") or params.get("q")
            return Answer(self.stock[url].get(query) or {"videos": [], "hits": []})
        return Answer(self.wiki(url, params) if self.wiki else {"query": {"pages": []}})


def sites(web=None, pixabay_key="b"):
    return K.Sites("a", pixabay_key, get=web or Web(), sleep=lambda s: None)


def card(order, title, fact="", subject="Geography", url="https://paper.example/a"):
    return {"id": f"SF-20261228-{order}", "order": order, "subject": subject, "title": title, "fact": fact,
            "why_it_matters": "", "source_url": url, "quality_report": {"passed": True, "checks": {}}}


def day(*cards):
    names = dict.fromkeys(c["subject"] for c in cards)
    return {"date": "2026-12-28", "facts": list(cards), "subjects": [{"name": n} for n in names]}


def model(scenes, fits=None, real=()):
    """scenes: searches per story; fits: words that a clip must have to be chosen by the judge."""
    def ask(prompt, rows, schema, parts=()):
        if prompt is K.IDEAS:
            return {r["id"]: {"id": r["id"], "scenes": scenes[r["id"]], "real": list(real)} for r in rows}
        if fits is None:
            return {}
        return {r["id"]: {"id": r["id"], **{
            k: [c["clip"] for c in r[k] if any(w in c["words"].lower() for w in fits)] for k in ("pexels", "pixabay", "real")}}
            for r in rows}
    return ask


def app_plays(story, pexels=PEXELS, pixabay=PIXABAY):
    """What the app in the Play Store shows, from the same answers."""
    query = story["image"].get("query") or story["subject"]
    found = app_choose(app_pexels(pexels.get(query) or {"videos": []}), story["id"])
    if found:
        return found[0]
    hits = (pixabay.get(query) or {"hits": []})["hits"]
    return (app_choose(hits, story["id"]) or {}).get("id")


PICTURE = lambda clip: b"\xff\xd8picture"                                                  # noqa: E731


def test_the_lists_are_those_of_the_app():
    own = K.pexels_clips(PEXELS["whale swimming"])
    assert [(int(c.uid), c.url) for c in own] == app_pexels(PEXELS["whale swimming"])
    assert own[0].url.endswith("-720.mp4") and own[1].words == "whale swimming in the sea"
    odd = {"videos": [video(9, "x", files=[
        {"quality": "hd", "file_type": "video/webm", "height": 720, "link": "https://a/1"},
        {"quality": "hd", "file_type": "video/mp4", "height": 720, "link": "http://a/2"},
        {"quality": "uhd", "file_type": "video/mp4", "height": 2160, "link": "https://a/3"},
        {"quality": "sd", "file_type": "video/mp4", "height": 360, "link": "https://a/4"}]), video(10, "y", files=[])]}
    odd["videos"][1]["video_files"] = []
    assert [c.url for c in K.pexels_clips(odd)] == [link for _, link in app_pexels(odd)] == ["https://a/3"]


def test_later_versions_get_a_sharp_file():
    """Pexels leaves the quality of new clips empty, so the app of today plays the smallest file."""
    sizes = [(360, 640), (720, 1280), (1080, 1920), (2160, 3840)]
    new = {"videos": [video(9, "x", files=[{"quality": None, "file_type": "video/mp4", "width": w, "height": h,
                                            "link": f"https://a/{h}"} for w, h in sizes])]}
    clip = K.pexels_clips(new)[0]
    assert clip.url == "https://a/640" and K.descriptor(clip, "x")["video_url"] == "https://a/1280"
    small = {"videos": [video(9, "x", files=[{"quality": "sd", "file_type": "video/mp4", "height": 960, "link": "https://a/960"}])]}
    assert K.descriptor(K.pexels_clips(small)[0], "x")["video_url"] == "https://a/960"


def test_the_app_plays_the_clip_that_fits():
    payload = day(card(1, "Whale numbers grow", "Aerial surveys counted whales near Greenland."),
                  card(2, "More whales in the north", "Whales return."))
    scenes = [["whale swimming", "ocean aerial"]] * 2
    counts = K.attach(payload, sites(), model(scenes, ["whale"]), PICTURE)
    one, two = payload["facts"]
    assert {app_plays(one), app_plays(two)} == {2, 5} and counts["related"] == 2
    for story in (one, two):
        assert story["image"]["asset_id"] == f"video-{app_plays(story)}" and M.valid(story["image"])
        assert story["image"]["credit_name"] == "Asha" and story["image"]["url"].startswith("https://images.pexels.com/videos/")
        # when Pexels has no more requests for the app, Pixabay has to fit too
        assert app_plays(story, pexels={}) == 51
    assert payload["subjects"][0]["cover_url"] == one["image"]["url"]


def test_both_sites_fit_when_there_is_such_a_pair():
    """The shortlist prefers a clip whose place holds something fitting on Pixabay as well."""
    ten = {"videos": [video(100 + n, "steam train") for n in range(10)]}
    spare = {"hits": [{"id": 200 + n, "duration": 9, "tags": tags, "user": "R", "videos": {"medium": {"url": "https://cdn.pixabay.com/a.mp4"}}}
                      for n, tags in enumerate(["snow", "toy train", "snow", "snow", "steam, train", "snow", "snow", "train", "snow", "snow"])]}
    web = Web(pexels={"steam train": ten}, pixabay={"steam train": spare})
    rows, spares = K.shortlist(card(1, "Kakori train action"), ["steam train"], sites(web), set(), 3)
    assert rows[0] == ("steam train", 4) and ("steam train", 4) in spares and ("steam train", 1) not in spares
    payload = day(card(1, "Kakori train action", subject="History"))
    K.attach(payload, sites(web), model([["steam train"]], ["train"]), PICTURE)
    assert app_plays(payload["facts"][0], {"steam train": ten}) == 104
    assert app_plays(payload["facts"][0], {}, {"steam train": spare}) == 204
    # the judge sees the pictures of both sites
    seen = []
    K.attach(day(card(1, "Kakori train action", subject="History")), sites(web), model([["steam train"]], ["train"]),
             lambda clip: seen.append(clip.source) or b"\xff\xd8")
    assert seen.count("pexels") == K.PICTURES and seen.count("pixabay") >= 1


def test_an_id_that_leads_to_both_places_may_not_exist():
    assert K.app_index(K.leading_id("SF-20261228-4", (3, 10), (4, 10)), 10) == 3
    with pytest.raises(ValueError):
        K.leading_id("SF-20261228-4", (3, 3))


def test_a_new_clip_gets_a_new_id():
    """The phone keeps the clip that it once found for an ID."""
    story = card(1, "Whale numbers grow")
    story["image"] = {"query": "ocean aerial", "asset_id": "video-7"}
    first = K.leading_id("SF-20261228-1", (3, 4))
    story["id"] = first
    payload = day(story)
    K.attach(payload, sites(pixabay_key=""), None, PICTURE, plan={"1": {"query": "whale swimming", "clip": 5}})
    assert app_plays(story) == 5 and story["id"] != first
    # the same clip again keeps its ID
    kept = story["id"]
    K.attach(payload, sites(pixabay_key=""), None, PICTURE, plan={"1": {"query": "whale swimming", "clip": 5}})
    assert story["id"] == kept


def test_without_a_model_the_words_decide_and_nothing_silly_is_shown():
    payload = day(card(1, "Whale numbers grow", "Surveys counted whales."))
    K.attach(payload, sites(), model([["whale swimming"]]), PICTURE)       # the judge does not answer
    assert app_plays(payload["facts"][0]) == 2                             # not the toy, not the woman
    story = "Hungary buys toys. The parliament in Budapest agreed."
    clip = K.Clip("pexels", "1", "hungarian parliament budapest", "", "", "")
    assert K.barred(clip, "Indian parliament meets") and not K.barred(clip, story + " Hungarian")
    # another country is no picture of an Indian place, but a story about China may show China
    temple = K.Clip("pexels", "1", "rainy day at traditional nepalese temple", "", "", "")
    assert K.elsewhere(temple, "New Year crowds at the temple of Puri") and not K.elsewhere(temple, "Nepal opens a temple")
    skyline = K.Clip("pexels", "2", "shanghai skyline china", "", "", "")
    assert K.elsewhere(skyline, "Chinese probe for Jupiter") and not K.elsewhere(skyline, "Chinese lab in Shanghai")


def test_a_story_without_a_fitting_clip_gets_one_of_its_subject():
    payload = day(card(1, "Commission appointed", "A panel was formed.", "Polity"),
                  card(2, "Second panel appointed", "Another panel was formed.", "Polity"),
                  card(3, "Third panel appointed", "One more panel was formed.", "Polity"))
    counts = K.attach(payload, sites(pixabay_key=""), None, PICTURE)
    assert [app_plays(c) for c in payload["facts"]] == [33506101, 27666180, 6101365] and counts["field"] == 3
    # clips of the last weeks come last
    payload = day(card(1, "Commission appointed", "A panel was formed.", "Polity"))
    K.attach(payload, sites(pixabay_key=""), None, PICTURE, used={"33506101", "27666180"})
    assert app_plays(payload["facts"][0]) == 6101365
    K.attach(payload, sites(pixabay_key=""), None, PICTURE, used={"33506101", "27666180", "6101365"})
    assert app_plays(payload["facts"][0]) == 33506101


def test_when_pexels_does_not_answer_the_app_gets_good_words():
    payload = day(card(1, "Commission appointed", "A panel was formed.", "Polity"))
    counts = K.attach(payload, sites(Web(pexels=None)), model([["parliament"]], ["flag"]), PICTURE)
    image = payload["facts"][0]["image"]
    assert counts["none"] == 1 and image["query"] == "indian flag" and image["source"] == "generated" and M.valid(image)


def test_answers_about_other_stories_are_ignored():
    def ask(prompt, rows, schema, parts=()):
        if prompt is K.IDEAS:
            return {r["id"]: {"id": r["id"], "scenes": ["whale swimming"], "real": []} for r in rows} | {9: {"id": 9}}
        numbers = [c["clip"] for r in rows for c in r["pexels"]]
        return {r["id"]: {"id": r["id"], "pexels": [999, *numbers], "pixabay": [], "real": [1]} for r in rows}
    payload = day(card(1, "Whale numbers grow"), card(2, "Whales return"), card(3, "Whales rest"))
    K.attach(payload, sites(pixabay_key=""), ask, PICTURE)
    first, second, third = (app_plays(c) for c in payload["facts"])
    assert len({first, second}) == 2 and {first, second} <= {2, 5, 3}      # each its own; the toy is never offered
    assert payload["facts"][0]["video"] is None and third != 1


def test_every_search_is_made_once_and_a_full_site_is_left_alone():
    web = Web()
    K.attach(day(card(1, "Whale numbers grow"), card(2, "Whales return")), sites(web),
             model([["whale swimming"]] * 2, ["whale"]), PICTURE)
    asked = [p.get("query") for u, p in web.asked if u == K.PEXELS]
    assert len(asked) == len(set(asked))
    assert {"query": "whale swimming", "per_page": 10, "orientation": "portrait"} == next(p for u, p in web.asked if u == K.PEXELS)
    full = Web(pexels=None)
    K.attach(day(card(1, "Whale numbers grow"), card(2, "Whales return")), sites(full),
             model([["whale swimming"], ["ocean aerial"]], ["whale"]), PICTURE)
    assert sum(u == K.PEXELS for u, _ in full.asked) == 1


# ---- Wikimedia Commons ----------------------------------------------------------------------------

def file(title="Bowhead whales", license="CC BY 3.0", groups=(), seconds=37, artist="<a href='x'>Kiliii Yuyan</a>", **more):
    name = title.replace(" ", "_")
    meta = {"LicenseShortName": license, "Artist": artist, "LicenseUrl": "https://creativecommons.org/licenses/by/3.0",
            "ImageDescription": "<p>Whales in Alaska</p>", **more}
    return {"pageid": abs(hash(title)) % 10 ** 6, "title": f"File:{title}.webm",
            "categories": [{"title": "Category:" + g} for g in groups],
            "videoinfo": [{"duration": seconds, "mime": "video/webm", "size": 10 ** 9, "width": 3840, "height": 2160,
                           "url": f"https://upload.wikimedia.org/a/{name}.webm?utm_source=x",
                           "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{name}.webm",
                           "thumburl": f"https://thumb.wikimedia.org/a/960px-{name}.jpg?utm_source=x",
                           "extmetadata": {k: {"value": v} for k, v in meta.items() if v},
                           "derivatives": [
                               {"transcodekey": "720p.vp9.webm", "bandwidth": 5_000_000, "src": "https://upload.wikimedia.org/t/720.webm", "width": 1280, "height": 720},
                               {"transcodekey": "480p.vp9.webm", "bandwidth": 900_000, "src": "https://upload.wikimedia.org/t/480.webm?x=1", "width": 854, "height": 480}]}]}


def test_only_recordings_that_an_app_may_show():
    good = [file(license=x) for x in ("CC BY 3.0", "CC BY-SA 4.0", "Public domain", "CC0", "GODL-India", "CC BY 2.5")]
    assert len(K.commons_clips(good)) == len(good)
    clip = K.commons_clips(good)[0]
    assert (clip.author, clip.url, clip.height) == ("Kiliii Yuyan", "https://upload.wikimedia.org/t/480.webm", 480)
    assert clip.words == "Bowhead whales. Whales in Alaska" and "?" not in clip.poster
    assert K.valid_real(K.recording(clip)) and "CC BY 3.0" in K.recording(clip)["credit_text"]
    bad = [file(license="CC BY-NC 2.0"), file(license="CC BY-ND 4.0"), file(license="GFDL"), file(license=""),
           file(license="Copyrighted free use"), file(Restrictions="trademarked"), file(NonFree="true"),
           file(groups=["Deletion requests/pending"]), file(groups=["License review needed (video)"]),
           file(groups=["Videos from YouTube"]), file(groups=["AI-generated videos"]),
           file(artist=""), file(seconds=2), file(seconds=3000)]
    assert K.commons_clips(bad) == []
    assert K.commons_clips([file(groups=["Videos from YouTube", "License reviewed by YouTubeReviewBot"])])
    assert K.commons_clips([file(license="Public domain", artist="")])[0].author == "Unknown author"
    assert not K.valid_real({**K.recording(clip), "url": "https://evil.example/a.webm"})
    assert not K.valid_real({**K.recording(clip), "license": "CC BY-NC 4.0"})


def test_the_article_comes_before_the_search_and_a_busy_search_is_asked_again():
    calls, waits = [], []

    def wiki(url, params):
        calls.append((url, params))
        if url == K.WIKIPEDIA:
            with_video = params["titles"] == "Bowhead whale"
            return {"query": {"pages": [{"title": params["titles"], "images": [
                {"title": "File:Song.ogg"}, {"title": "File:Map.png"}, *([{"title": "File:Bowhead whales.webm"}] if with_video else [])]}]}}
        if "titles" in params:
            return {"query": {"pages": [file()]}}
        busy = sum("gsrsearch" in p for _, p in calls) < 3
        return {"error": {"code": "cirrussearch-too-busy-error"}} if busy else {"query": {"pages": [file("Seahorse")]}}

    place = K.Sites("", "", get=Web(wiki), sleep=waits.append)
    assert [c.words[:8] for c in place.commons("Bowhead whale")] == ["Bowhead "] and not waits
    assert calls[1][1]["titles"] == "File:Bowhead whales.webm"
    assert place.commons("Seahorse")[0].words.startswith("Seahorse") and waits == [4, 4]
    # one run does not wait for ever
    never = K.Sites("", "", get=Web(lambda u, p: {"error": {"code": "busy"}}), sleep=waits.append)
    assert [never.commons(n) for n in "abc"] == [[], [], []] and never.waited <= 2 * K.PATIENCE


def test_a_real_recording_is_kept_for_later_versions_of_the_app():
    def wiki(url, params):
        images = [{"title": "File:Bowhead whales.webm"}] if params.get("titles") == "Bowhead whale" else []
        return {"query": {"pages": [{"images": images}] if url == K.WIKIPEDIA else [file()]}}
    payload = day(card(1, "Whale numbers grow", url="https://en.wikipedia.org/wiki/Bowhead_whale"))
    counts = K.attach(payload, sites(Web(wiki)), model([["whale swimming"]], ["whale"]), PICTURE)
    story = payload["facts"][0]
    assert counts["real"] == 1 and story["video"]["credit_url"].endswith("File:Bowhead_whales.webm")
    assert app_plays(story) in (2, 5)                    # and the app of today still finds its clip
    FirestoreStore._check(payload)
    story["video"]["url"] = "https://elsewhere.example/x.webm"
    with pytest.raises(ValueError):
        FirestoreStore._check(payload)


# ---- the days ----------------------------------------------------------------------------------------

def test_new_clips_for_a_published_day_leave_its_texts_alone(monkeypatch):
    stock = sites(pixabay_key="")
    monkeypatch.setattr(K, "Sites", lambda *keys: stock)
    monkeypatch.setattr(pipeline, "ROOT", Path("/nowhere"))
    store = MemoryStore()
    old = day(card(1, "Commission appointed", "A panel was formed.", "Polity"))
    old.update(status="published")
    before = day(card(1, "Older story", subject="Polity"))
    before["facts"][0]["image"] = {"asset_id": "video-33506101"}
    store.docs = {"2026-12-28": old, "2026-12-27": before}
    assert store.latest() == "2026-12-28"
    assert pipeline.remake_clips(Settings(), store, "2026-12-28", save=False) and "image" not in store.docs["2026-12-28"]["facts"][0]
    pipeline.remake_clips(Settings(), store, "2026-12-28")
    new = store.docs["2026-12-28"]["facts"][0]
    assert app_plays(new) == 27666180                    # yesterday's flag is not shown again
    assert {k: new[k] for k in ("title", "fact", "order", "source_url")} == {k: old["facts"][0][k] for k in ("title", "fact", "order", "source_url")}
    said = []
    assert pipeline.check_clips(Settings(), store.docs["2026-12-28"], said.append) == 1 and said[-1].startswith("1 of 1")


class Firestore:
    """The little of Firestore that a change to a published day needs."""

    def __init__(self, days, name=None):
        self.days, self.name, self.updates = days, name, []
        self.exists, self.update_time = name in days, "t1"
        self.reference = type("Ref", (), {"path": f"science_facts/{name}"})()

    def document(self, name):
        doc = Firestore(self.days, name)
        doc.updates = self.updates
        return doc

    def get(self):
        return self

    def to_dict(self):
        return copy.deepcopy(self.days[self.name])

    def write_option(self, last_update_time):
        return last_update_time

    def update(self, data, option):
        self.updates.append((self.name, json.loads(json.dumps(data, default=str)), option))


def test_a_story_can_be_taken_out_of_the_stored_day(monkeypatch, tmp_path):
    stock = sites(pixabay_key="")
    monkeypatch.setattr(K, "Sites", lambda *keys: stock)
    monkeypatch.setattr(pipeline, "ROOT", tmp_path)
    monkeypatch.setenv("SCIENCE_BACKUP", str(tmp_path / "before.jsonl"))
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans" / "2026-12-28.json").write_text('{"1": {"drop": "it says the opposite of the source"}}')
    payload = day(card(1, "Boy tests positive", subject="Biology"), card(2, "Whale numbers grow"))
    K.attach(payload, stock, model([["whale swimming"]] * 2, ["whale"]), PICTURE)
    stored = K.slim(payload)
    store = FirestoreStore.__new__(FirestoreStore)
    store._col = store._db = Firestore({"2026-12-28": stored})
    pipeline.remake_clips(Settings(), store, "2026-12-28")
    (name, data, option), = store._db.updates
    assert name == "2026-12-28" and option == "t1" and data["count"] == 1
    assert data["facts"] == [json.loads(json.dumps({**stored["facts"][1], "subject_order": 1}))]
    assert "Boy tests positive" in (tmp_path / "before.jsonl").read_text()
    # a picture that nobody has checked is refused
    payload["facts"][1]["image"] = {**stored["facts"][1]["image"], "url": "https://evil.example/a.jpg"}
    with pytest.raises(ValueError):
        store.save_clips("2026-12-28", payload)


def test_clips_chosen_by_hand_come_first():
    payload = day(card(1, "Whale numbers grow"), card(2, "Panel formed", subject="Polity"))
    plan = {"1": {"query": "ocean aerial", "clip": 7, "pixabay": [6, 9]}}
    counts = K.attach(payload, sites(), None, PICTURE, plan=plan)
    assert K.app_index(payload["facts"][0]["id"], 9) == 6     # seen on the day the plan was made
    assert app_plays(payload["facts"][0]) == 7 and app_plays(payload["facts"][1]) == 33506101
    assert counts["related"] == counts["field"] == 1
    for file_ in (Path(__file__).resolve().parent.parent / "plans").glob("*.json"):
        for order, row in json.loads(file_.read_text()).items():
            assert order.isdigit() and ({"query", "drop"} | set(pipeline.TEXTS)) & set(row)
            assert all(len(row.get(field) or "") <= size for field, size in pipeline.TEXTS.items())
            if "query" in row:
                assert str(row["clip"]).isdigit() and len(row["pixabay"]) == 2
                assert row.get("real", "File:").startswith("File:")


def test_corrections_change_only_what_they_name(monkeypatch, tmp_path):
    stock = sites(pixabay_key="")
    monkeypatch.setattr(K, "Sites", lambda *keys: stock)
    monkeypatch.setattr(pipeline, "ROOT", tmp_path)
    (tmp_path / "plans").mkdir()
    cards = [card(1, "Boy tests positive", "He has a virus.", "Biology"), card(2, "Whale numbers grow", "Wrong."),
             card(3, "Whales rest", "Right."), card(4, "Panel formed", "Fine.", "Polity")]
    payload = day(*cards)
    payload["subjects"] = [{"name": n, "count": c} for n, c in (("Biology", 1), ("Geography", 2), ("Polity", 1))]
    K.attach(payload, stock, model([["whale swimming"]] * 4, ["whale"]), PICTURE)
    store = MemoryStore()
    store.docs["2026-12-28"] = copy.deepcopy(payload)
    (tmp_path / "plans" / "2026-12-28.json").write_text(json.dumps({
        "1": {"drop": "the source says negative"}, "2": {"fact": "Surveys counted more whales.", "why_it_matters": ""},
        "3": {"query": "ocean aerial", "clip": 7, "pixabay": [0, 1]}}))
    monkeypatch.setattr(pipeline.guarded, "generate", lambda *a, **k: pytest.fail("no model is needed for this"))
    pipeline.remake_clips(Settings(gemini_api_key="x"), store, "2026-12-28")
    new = store.docs["2026-12-28"]
    assert [c["order"] for c in new["facts"]] == [2, 3, 4] and new["count"] == 3
    assert [(s["name"], s["count"]) for s in new["subjects"]] == [("Geography", 2), ("Polity", 1)]
    two, three, four = new["facts"]
    assert two["fact"] == "Surveys counted more whales." and two["title"] == "Whale numbers grow" and two["why_it_matters"] is None
    assert two["id"] == payload["facts"][1]["id"] and four == {**payload["facts"][3], "subject_order": 1}
    assert app_plays(three) == 7 and three["fact"] == "Right."
    with pytest.raises(ValueError):
        pipeline.correct(copy.deepcopy(payload), {"2": {"title": "x" * 61}})


def test_the_stored_day_is_small_but_has_all_that_the_app_reads():
    payload = day(card(1, "Whale numbers grow"))
    K.attach(payload, sites(), model([["whale swimming"]], ["whale"]), PICTURE)
    full, kept = payload["facts"][0]["image"], K.slim(payload)["facts"][0]["image"]
    # ScienceFact.fromFirestore of the app; a missing one is read as empty
    for field in ("url", "thumb_url", "avg_color", "credit_name", "credit_url", "provider", "query",
                  "video_url", "video_thumb_url", "video_provider", "video_credit_name"):
        assert kept.get(field) == full.get(field)
    assert "author_url" in payload["facts"][0]["image"] and "author_url" not in kept and kept["source"] == "pexels"
    assert K.clips_of(K.slim(payload)["facts"]) == {str(app_plays(payload["facts"][0]))}


def test_every_subject_has_clips_for_the_last_resort():
    assert set(FIELDS) == set(SUBJECT_NAMES)
    for rows in FIELDS.values():
        assert len(rows) >= 2
        for query, good, spare in rows:
            assert re.fullmatch(r"[a-z ]{3,40}", query) and re.fullmatch(r"[\d ]+", good) and re.fullmatch(r"[\d ]+", spare)
            assert len(good.split()) >= 3


def test_unchecked_stories_are_refused():
    payload = day(card(1, "x"))
    payload["facts"][0]["quality_report"] = {"passed": False}
    with pytest.raises(ValueError):
        K.attach(payload, sites(), None, PICTURE)


def test_every_search_gets_its_place_among_the_pictures():
    """'earthworm animal' is only half in the words of the site, and still the best search."""
    names = {"kerala forest": "kerala forest green", "earthworm animal": "close up earthworm soil", "field work": "farmer field work"}
    stock = sites(pixabay_key="")
    stock.lists.update({("pexels", q): [K.Clip("pexels", f"{q[:2]}{n}", w, "https://www.pexels.com/video/x-1/", "A", "https://x")
                                        for n in range(10)] for q, w in names.items()})
    rows, _ = K.shortlist({"title": "Most earthworms live nowhere else"}, list(names), stock, set())
    assert {q for q, _ in rows} == set(names) and len(rows) == K.PICTURES


def test_a_bare_word_is_no_search():
    answer = {0: {"id": 0, "scenes": ["building", "indian farmer field", "landscape"], "real": []}}
    assert K.ideas([card(1, "A bill")], lambda *_: answer)[0]["scenes"] == ["indian farmer field"]
