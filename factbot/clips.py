"""A clip for every story that shows what the story is about.

The app in the Play Store cannot be told which clip to play (1.11 and older, VideoRepository.kt).
It searches with the words in image.query, on Pexels, and on Pixabay when Pexels gives nothing. It
keeps the clips of 5 to 120 seconds and takes number hash(story ID) % how many there are. Until
December 2026 image.query was empty, so it searched for "Polity" and showed foreign ballot boxes.

So this module makes the same search, looks for a clip in the answer that fits the story, and gives
the story an ID that leads the app to exactly that clip. No new app version is needed for this.

`video` of a story holds a real recording from Wikimedia Commons with a free licence, if there is
one. The app of today does not read it. A later version can play it without any search.
"""
from __future__ import annotations

import base64
import logging
import re
import time
from dataclasses import dataclass
from html import unescape
from math import gcd
from urllib.parse import unquote, urlsplit

import requests

from acenews import config as C, editor as E, media as M
from .config import USER_AGENT
from .fields import FIELDS

log = logging.getLogger(__name__)

PEXELS = "https://api.pexels.com/videos/search"
PIXABAY = "https://pixabay.com/api/videos/"
COMMONS = "https://commons.wikimedia.org/w/api.php"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"

SCENES = 3                 # searches for one story; Pexels allows 200 an hour, the app's own included
PICTURES = 6               # pairs of clips of one story that the model looks at
STORIES_A_REQUEST = 3      # keeps a request below the 15,000 tokens a minute of the reserve model
REAL_SECONDS = (4, 600)    # shorter ones are loops, longer ones speeches and films
REAL_BITS = 3_000_000      # a second, what a phone can stream on mobile data
PATIENCE = 300             # seconds that all waiting for the search of Commons may take in one run


@dataclass(frozen=True)
class Clip:
    source: str            # pexels, pixabay or wikimedia
    uid: str
    words: str             # what the site says about it
    page: str
    author: str
    url: str               # the file that the phone plays today
    poster: str = ""       # its first picture
    author_url: str = ""
    seconds: int = 0
    width: int = 0
    height: int = 0
    license: str = ""
    license_url: str = ""
    sharp: str = ""        # a better file for later versions of the app


# ---- How the app chooses. Every line has to agree with VideoRepository.kt -------------------------

def app_index(story_id: str, count: int) -> int:
    """(factId.hashCode() and Int.MAX_VALUE) % list.size"""
    h = 0
    for char in story_id:
        h = (31 * h + ord(char)) & 0xFFFFFFFF
    return (h & 0x7FFFFFFF) % count


def leading_id(base: str, *wanted: tuple[int, int], old: str | None = None) -> str:
    """The story ID, with a number behind it if needed, that leads the app to these places.
    wanted: (place, number of clips), for Pexels and for Pixabay. If no ID leads to both, Pexels counts.
    old: an ID that phones already know with another clip. They keep the clip of an ID for good."""
    for n in range(20000):
        story_id = f"{base}-{n}" if n else base
        if story_id != old and all(app_index(story_id, count) == place for place, count in wanted):
            return story_id
    if len(wanted) == 1:
        raise ValueError("no such ID")
    return leading_id(base, wanted[0], old=old)


def together(place: int, count: int, others: list[int], other_count: int) -> int | None:
    """The first of the others that one ID can reach together with this place. The app takes the
    same hash for both sites, so with two lists of ten it takes the same number in both."""
    step = gcd(count, other_count)
    return next((p for p in others if (p - place) % step == 0), None)


def _long_enough(seconds) -> bool:
    return isinstance(seconds, (int, float)) and 5 <= seconds <= 120


def pexels_clips(data: dict) -> list[Clip]:
    """The clips among which the app chooses, in its order."""
    clips = []
    for v in data.get("videos") or []:
        if not _long_enough(v.get("duration")):
            continue
        files = [f for f in v.get("video_files") or []
                 if str(f.get("link")).startswith("https://") and f.get("file_type") == "video/mp4"]
        hd = [f for f in files if f.get("quality") == "hd"]
        file = next((f for f in hd if f.get("height") in (720, 1280)), None) or next(iter(hd or files), None)
        if not file:
            continue
        # Pexels names the quality only for older clips. For the others the app takes the first and
        # smallest file, 360 x 640. A later version can play image.video_url instead.
        sharp = min((f for f in files if 1280 <= (f.get("height") or 0) <= 1920), key=lambda f: f["height"], default=file)
        user = v.get("user") or {}
        page, poster = str(v.get("url") or ""), str(v.get("image") or "")
        clips.append(Clip("pexels", str(v.get("id")), f"{_name(page)} {_name(poster)}".strip(), page,
                          str(user.get("name") or ""), file["link"], poster, str(user.get("url") or ""),
                          int(v["duration"]), int(file.get("width") or 0), int(file.get("height") or 0),
                          "Pexels License", sharp=sharp["link"]))
    return clips


def pixabay_clips(data: dict) -> list[Clip]:
    clips = []
    for v in data.get("hits") or []:
        videos = v.get("videos") or {}
        file = videos.get("medium") or videos.get("large") or {}
        if _long_enough(v.get("duration")) and str(file.get("url") or "").strip():
            clips.append(Clip("pixabay", str(v.get("id")), _plain(v.get("tags")), str(v.get("pageURL") or ""),
                              str(v.get("user") or ""), file["url"], str(file.get("thumbnail") or ""),
                              seconds=int(v["duration"]), license="Pixabay Content License"))
    return clips


# ---- Words ---------------------------------------------------------------------------------------

def _plain(text) -> str:
    return " ".join(re.findall(r"[^\W\d_]+", unquote(unescape(str(text or ""))).casefold()))


def _name(url: str) -> str:
    """The words in the last part of an address: /video/indian-flag-waving-33506101/"""
    last = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return " ".join(w for w in _plain(last).split() if w not in {"pexels", "photo", "free", "video", "videos", "of"})


_ENDING = re.compile(r"(?:ies|es|s|ing|ed|n|y)$")


def _stems(text) -> set[str]:
    """Words without their endings, so that 'rockets' finds 'rocket' and 'Indian' finds 'India'."""
    return {_ENDING.sub("", w) if len(w) > 4 else w for w in _plain(text).split() if len(w) > 2}


# Never the background of a news story, unless the story itself has the word.
AVOID = re.compile(
    r"\b(?:toys?|cartoons?|cosplay|fashion|modell?ing|selfie|part(?:y|ies)|christmas|halloween|easter|wedding|"
    r"bride|danc(?:e|er|ers|ing)|makeup|swimsuit|bikini|kids?|child(?:ren)?|boys?|girls?|bab(?:y|ies)|"
    r"cutouts?|stop motion|bitcoins?|crypto\w*|barista|wine|beer|hungarian?|hungary|budapest|reichstag|"
    r"german(?:y)?|westminster|thailand|baht|dollars?|euros?|nigerian?|kremlin|swiss|switzerland|turkish|dutch)\b",
    re.I)
# A temple in Nepal is no picture of Puri, and a river in Iceland none of Kerala.
FAR = 0.6
ELSEWHERE = re.compile(
    r"\b(?:nepal(?:ese|i)?|kathmandu|bhaktapur|bangladeshi?|dhaka|sri lankan?|bhutan(?:ese)?|tibet(?:an)?|myanmar|bangkok|"
    r"indonesian?|bali|vietnam(?:ese)?|hanoi|malaysian?|singapore|philippines?|manila|japan(?:ese)?|kyoto|osaka|"
    r"korean?|seoul|chinese|shanghai|hong kong|taiwan(?:ese)?|mongolian?|iran(?:ian)?|iraqi?|israeli?|egypt(?:ian)?|"
    r"cairo|morocc(?:o|an)|sahara|namibian?|kenyan?|africa(?:n)?|ethiopian?|turkey|bosphorus|greece|greek|athens|"
    r"venice|milan|spain|spanish|barcelona|madrid|portug(?:al|uese)|lisbon|austrian?|czech|prague|poland|polish|"
    r"sweden|swedish|norw(?:ay|egian)|finland|denmark|iceland(?:ic)?|ireland|irish|scotland|scottish|netherlands|"
    r"amsterdam|belgium|ukrain(?:e|ian)|kyiv|chernobyl|mexic(?:o|an)|brazil(?:ian)?|argentina|chile|peru|cuban?|"
    r"canadian|niagara|california|florida|miami|chicago|los angeles|las vegas|hawaii|alaska|texas|australian?|"
    r"new zealand|statue of liberty|saudi|qatar|kuwait|abu dhabi)\b", re.I)


def barred(clip: Clip, story: str) -> bool:
    words = set(_plain(story).split())
    return any(not set(_plain(m.group(0)).split()) <= words
               for pattern in (AVOID, C.FOREIGN) for m in pattern.finditer(clip.words))


def elsewhere(clip: Clip, story: str) -> bool:
    """Was it filmed in a country that the story is not about? Good for a whale or a wave, but such a
    clip comes after all others. A story about 'Chinese' scientists may show China."""
    starts = {w[:4] for w in _plain(story).split()}
    return any(not {w[:4] for w in _plain(m.group(0)).split()} <= starts for m in ELSEWHERE.finditer(clip.words))


def likeness(query: str, clip: Clip) -> float:
    """How much of the search is in what the site says about the clip, 0 to 1."""
    wanted = _stems(query)
    return len(wanted & _stems(clip.words)) / len(wanted) if wanted else 0.0


# ---- The three sites -----------------------------------------------------------------------------

class Sites:
    """The searches of one run. Each is made once, and a site that refuses is left alone."""

    def __init__(self, pexels_key: str = "", pixabay_key: str = "", get=requests.get, sleep=time.sleep):
        self.keys = {"pexels": pexels_key, "pixabay": pixabay_key}
        self.get, self.sleep = get, sleep
        self.off: set[str] = {name for name, key in self.keys.items() if not key}
        self.lists: dict[tuple[str, str], list[Clip]] = {}
        self.waited = 0

    def _ask(self, site: str, url: str, **kwargs) -> dict | None:
        if site in self.off:
            return None
        try:
            r = self.get(url, timeout=25, **kwargs)
            if r.status_code == 200:
                return r.json()
            log.warning("%s answered HTTP %s", site, r.status_code)
            if r.status_code in (400, 401, 403, 429):
                self.off.add(site)
        except (requests.RequestException, ValueError) as exc:
            log.warning("%s did not answer: %s", site, type(exc).__name__)
        return None

    def _once(self, site: str, query: str, make) -> list[Clip]:
        if (site, query) not in self.lists:
            self.lists[site, query] = make()
        return self.lists[site, query]

    def pexels(self, query: str) -> list[Clip]:
        return self._once("pexels", query, lambda: pexels_clips(self._ask(
            "pexels", PEXELS, params={"query": query, "per_page": 10, "orientation": "portrait"},
            headers={"Authorization": self.keys["pexels"]}) or {}))

    def pixabay(self, query: str) -> list[Clip]:
        return self._once("pixabay", query, lambda: pixabay_clips(self._ask(
            "pixabay", PIXABAY,
            params={"key": self.keys["pixabay"], "q": query, "per_page": 10, "video_type": "film"}) or {}))

    def commons(self, terms: str) -> list[Clip]:
        """Real recordings that everybody may use. terms: a name, or File:Name.webm for one file."""
        return self._once("wikimedia", terms, lambda: self._recordings(terms))

    def _recordings(self, terms: str) -> list[Clip]:
        if terms.startswith("File:"):
            return self._files([terms])
        # The videos in the Wikipedia article of that name were put there by people who know the
        # subject, and reading them needs no search.
        pages = self._wiki(WIKIPEDIA, titles=terms, redirects=1, prop="images", imlimit=500)
        titles = [f["title"] for p in pages for f in p.get("images") or []
                  if re.search(r"\.(?:webm|ogv)$", f.get("title", ""), re.I)]
        return self._files(titles[:12]) or commons_clips(self._wiki(
            COMMONS, **DETAILS, generator="search", gsrnamespace=6, gsrlimit=10, gsrsearch=terms + " filetype:video"))

    def _files(self, titles: list[str]) -> list[Clip]:
        found = commons_clips(self._wiki(COMMONS, **DETAILS, titles="|".join(titles))) if titles else []
        return sorted(found, key=lambda c: c.seconds > 180)      # the short ones first

    def _wiki(self, url: str, **params) -> list[dict]:
        """The search of Commons often says that it is too busy, for minutes. It is asked again, but
        all waiting of a run together has an end."""
        while True:
            data = self._ask("wikimedia", url, headers={"User-Agent": USER_AGENT}, params={
                "action": "query", "format": "json", "formatversion": 2, **params}) or {}
            if "error" not in data:
                return (data.get("query") or {}).get("pages") or []
            if self.waited >= PATIENCE:
                if self.waited < 2 * PATIENCE:
                    log.warning("Commons is too busy, no more waiting: %s", str(data["error"].get("code"))[:60])
                    self.waited = 2 * PATIENCE
                return []
            self.sleep(4)
            self.waited += 4


DETAILS = {
    "prop": "videoinfo|categories", "cllimit": "max", "viprop": "url|size|mime|extmetadata|derivatives",
    "viurlwidth": 960, "viextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|ImageDescription|Restrictions|NonFree",
}
FREE = re.compile(r"(?:public domain|cc0|cc[ -]by(?:[ -]sa)?[ -][1-4]\.\d|godl-india)", re.I)
OWNERLESS = re.compile(r"public domain|cc0", re.I)
UNSAFE = re.compile(
    r"license review needed|unreviewed|deletion|copyvio|copyright violation|missing (?:permission|license|source)|"
    r"(?:no|without|lacking) (?:permission|license|source)|disputed|non-?free|fair use|\bai[- ]generated|"
    r"generated by (?:ai|artificial)|artificial intelligence generated", re.I)


def commons_clips(pages: list[dict]) -> list[Clip]:
    """Only files whose licence allows an app to show them, and that nobody has asked to delete."""
    clips = []
    for page in sorted(pages, key=lambda p: p.get("index", 0)):
        info = (page.get("videoinfo") or [{}])[0]
        meta = {k: _text(v.get("value")) for k, v in (info.get("extmetadata") or {}).items()}
        license, author = meta.get("LicenseShortName", ""), meta.get("Artist", "")[:70].strip()
        groups = " | ".join(c.get("title", "") for c in page.get("categories") or [])
        if not FREE.fullmatch(license) or meta.get("Restrictions") or meta.get("NonFree") or UNSAFE.search(groups):
            continue
        # A film from YouTube is safe when somebody at Commons has seen its licence there.
        if re.search("youtube", groups, re.I) and not re.search(r"licen[sc]e reviewed|reviewed files", groups, re.I):
            continue
        if not author and not OWNERLESS.search(license):
            continue
        seconds = info.get("duration") or 0
        file = _light_file(info)
        if not file or not REAL_SECONDS[0] <= seconds <= REAL_SECONDS[1]:
            continue
        title = page.get("title", "").removeprefix("File:").rsplit(".", 1)[0]
        clips.append(Clip("wikimedia", str(page.get("pageid")), f"{title}. {meta.get('ImageDescription', '')}"[:260],
                          info.get("descriptionurl", ""), author or "Unknown author", file[0],
                          (info.get("thumburl") or "").split("?")[0], "", round(seconds), file[1], file[2],
                          license, meta.get("LicenseUrl", "")))
    return clips


def _text(value) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", str(value or ""))).split())


def _light_file(info: dict) -> tuple[str, int, int] | None:
    """A version that a phone can play and stream: 720p if it is not too heavy, else a smaller one."""
    files = {d.get("transcodekey"): d for d in info.get("derivatives") or []}
    for key in ("720p.vp9.webm", "480p.vp9.webm", "360p.vp9.webm"):
        d = files.get(key)
        if d and d.get("src") and (d.get("bandwidth") or 0) <= REAL_BITS:
            return d["src"].split("?")[0], int(d.get("width") or 0), int(d.get("height") or 0)
    size, seconds = info.get("size") or 0, info.get("duration") or 0
    if info.get("mime") == "video/webm" and seconds and size * 8 / seconds <= REAL_BITS and info.get("url"):
        return info["url"].split("?")[0], int(info.get("width") or 0), int(info.get("height") or 0)
    return None


def valid_real(video: dict) -> bool:
    """The last look before a recording is published."""
    return bool(
        isinstance(video, dict) and video.get("source") == "wikimedia"
        and M.trusted(video.get("url"), {"upload.wikimedia.org"})
        and M.trusted(video.get("credit_url"), {"commons.wikimedia.org"})
        and FREE.fullmatch(video.get("license") or "") and video.get("credit_name"))


# ---- What to look for, and what fits --------------------------------------------------------------

STR, INT = {"type": "STRING"}, {"type": "INTEGER"}


def _list(item):
    return {"type": "ARRAY", "items": item}


IDEAS_SCHEMA = E.schema({"id": INT, "scenes": _list(STR), "real": _list(STR)})
IDEAS = f"""Each record is a short story in an app for Indian exam students. A video clip plays behind it.
scenes: {SCENES} searches for a stock video site, 2 or 3 simple English words each:
first the thing itself, as a camera would film it ('earthworm soil', 'human liver model', 'factory smoke');
then the same subject in other words or from another side ('garden worm compost', 'doctor liver scan');
last a wider scene of its field that surely exists ('indian farmer field', 'laboratory microscope', 'galaxy stars').
Every search is a picture that belongs to this story. A bare word such as 'building', 'landscape', 'animal' or
'machine' finds anything and is useless. The examples only show the kind of answer, take your own words.
The site knows no laws, commissions, schemes, missions or names of persons, so turn these into a picture: a tax rule
into 'indian rupee notes', a judgment into 'judge gavel', a satellite into 'satellite orbiting earth', digital money
into 'mobile payment', a proof into 'mathematics blackboard', gravitational waves into 'black hole', El Nino into
'ocean waves'. Say 'india' or 'indian' when the scene should look Indian, and the state when the place matters:
'kerala forest', 'odisha temple', 'rajasthan desert'. Each search must be different.
real: up to 2 searches for Wikimedia Commons, which keeps real recordings: the proper name of the thing, place,
species, mission, person or event that the story is about, 1 to 4 words. Empty when nothing of it was ever filmed."""

JUDGE_SCHEMA = E.schema({"id": INT, "pexels": _list(INT), "pixabay": _list(INT), "real": _list(INT)})
JUDGE = """Each record is a short story in an app for Indian exam students. Choose the video clip that plays behind
it. You see the first picture of the clips and the words of the site, for the real ones only the words.
For every story give the numbers of all its clips that fit, the best first, in the list where they stand.
A clip fits when it shows the thing, place, animal, material or work that the story is about, or else plainly the
field of the story, and a student would agree. It does not fit when it shows
- a flag, money, a building, a temple, a uniform or a street of a country that the story is not about,
- a person who poses or looks into the camera, children, a celebration,
- a toy, a cartoon, a product, a brand,
- writing that can be read and names something else, such as COVID-19 on a phone in a story about payments,
- another event, disaster, war or person than the one in the story, or anything that gives a wrong idea of it,
- almost nothing: a dark, empty or blurred picture.
An empty list is a good answer when no clip fits.
real: true recordings. Take one only if it shows the very thing, place, species, mission, person or event that the
story names. A speech or a talk about it does not count."""


def _records(cards: list[dict]) -> list[dict]:
    """What the models read about each story. The address of the source often names the subject best."""
    return [{"id": i, "subject": c.get("subject", ""), "title": c.get("title", ""), "text": c.get("fact", ""),
             "more": c.get("why_it_matters") or "", "address": _name(c.get("source_url", "")) or
             _plain(urlsplit(c.get("source_url", "")).path)[-120:]} for i, c in enumerate(cards)]


def article_name(card: dict) -> list[str]:
    """A story from Wikipedia names its article itself."""
    parts = urlsplit(card.get("source_url") or "")
    if parts.netloc == "en.wikipedia.org" and parts.path.startswith("/wiki/"):
        return [unquote(parts.path[6:]).replace("_", " ")]
    return []


BARE = set("animal animals building buildings city country forest india indian landscape machine machines material nature "
           "office people person place plant plants sky water work worker world".split())


def ideas(cards: list[dict], ask) -> dict[int, dict]:
    """Searches for every story: {number: {"scenes": [...], "real": [...]}}"""
    found = {}
    for i, x in ask(IDEAS, _records(cards), IDEAS_SCHEMA).items():
        if 0 <= i < len(cards):
            tidy = {k: list(dict.fromkeys(" ".join(_plain(q).split()[:5]) for q in x.get(k) or [] if _plain(q)))
                    for k in ("scenes", "real")}
            # Proper names keep their numbers (Agni 5, INS Arihant S2) in a search on Commons.
            tidy["scenes"] = [q for q in tidy["scenes"] if set(q.split()) - BARE] or tidy["scenes"]
            tidy["real"] = list(dict.fromkeys(" ".join(E.words(str(q))[:5]) for q in x.get("real") or [] if E.words(str(q))))
            found[i] = {"scenes": tidy["scenes"][:SCENES], "real": tidy["real"][:2]}
    return found


@dataclass
class Choice:
    """All clips that were looked at for one story, and which of them fit, the best first."""
    pexels: list[tuple[str, int]]       # (search, place in its list)
    pixabay: list[tuple[str, int]]
    real: list[Clip]


def shortlist(card: dict, scenes: list[str], sites: Sites, used: set[str], size: int = PICTURES):
    """The most promising clips of all searches of one story, and for each the best clip on Pixabay that
    the same ID reaches. The app asks Pixabay as soon as Pexels refuses, and Pexels answers only 200
    searches an hour for all phones together."""
    story = " ".join(str(card.get(k) or "") for k in ("title", "fact", "why_it_matters", "source_url"))
    rows, seen = [], set()
    for n, query in enumerate(scenes):
        clips, others = sites.pexels(query), sites.pixabay(query)
        likes = {p: likeness(query, c) - FAR * elsewhere(c, story)
                 for p, c in enumerate(others) if not barred(c, f"{story} {query}")}
        for place, clip in enumerate(clips):
            if clip.uid in seen or clip.uid in used or not clip.words or barred(clip, f"{story} {query}"):
                continue
            seen.add(clip.uid)
            spare = together(place, len(clips), sorted(likes, key=lambda p: (-likes[p], p)), len(others)) if likes else None
            rows.append((2 * likeness(query, clip) - 2 * FAR * elsewhere(clip, story) + 0.7 * likes.get(spare, 0)
                         + 0.1 * (clip.height >= 1280) - 0.05 * place - 0.3 * n, n, place, spare))
    rows.sort(key=lambda r: (-r[0], r[1], r[2]))
    # Every search gets its chance: the words of the site say little about how well a clip fits.
    ranks: dict[int, int] = {}
    first, later = [], []
    for row in rows:
        ranks[row[1]] = ranks.get(row[1], 0) + 1
        (first if ranks[row[1]] <= max(1, size // len(scenes) + (row[1] == 0)) else later).append(row)
    rows = sorted((first + later)[:size], key=lambda r: (-r[0], r[1], r[2]))
    return ([(scenes[n], place) for _, n, place, _ in rows],
            list(dict.fromkeys((scenes[n], spare) for _, n, _, spare in rows if spare is not None)))


def by_words(rows: list[tuple[str, int]], search) -> list[tuple[str, int]]:
    """Without a model: a clip fits when the site uses nearly all words of the search for it."""
    return [(q, p) for q, p in rows if likeness(q, search(q)[p]) >= 0.65]


def judge(cards, options: dict[int, Choice], sites: Sites, ask, look) -> dict[int, Choice]:
    """Asks a model that sees the first pictures which clips fit. Stories without an answer are missing."""
    result = {}
    numbers = [i for i in sorted(options) if options[i].pexels or options[i].real]
    records = _records(cards)
    for start in range(0, len(numbers), STORIES_A_REQUEST):
        batch, count, places, parts, rows = numbers[start:start + STORIES_A_REQUEST], 0, {}, [], []
        for i in batch:
            row = {**records[i], "pexels": [], "pixabay": [], "real": []}
            row.pop("address")
            option = options[i]
            for kind, entries in (("pexels", option.pexels), ("pixabay", option.pixabay), ("real", option.real)):
                for entry in entries:
                    clip = entry if kind == "real" else getattr(sites, kind)(entry[0])[entry[1]]
                    picture = look(clip) if kind != "real" else None
                    if kind != "real" and picture is None:
                        continue
                    count += 1
                    places[count] = (i, kind, entry)
                    row[kind].append({"clip": count, "words": clip.words[:160]})
                    if picture:
                        parts += [{"text": f"Clip {count}, for story {i}:"}, {"inline_data": {
                            "mime_type": "image/jpeg", "data": base64.b64encode(picture).decode()}}]
            rows.append(row)
        for i, x in ask(JUDGE, rows, JUDGE_SCHEMA, parts).items():
            if i in batch:
                fits = {k: [places[n][2] for n in dict.fromkeys(x.get(k) or []) if places.get(n, ())[:2] == (i, k)]
                        for k in ("pexels", "pixabay", "real")}
                result[i] = Choice(**fits)
    return result


def small_picture(clip: Clip, get=requests.get) -> bytes | None:
    url = clip.poster.split("?")[0]
    url = url.replace("_medium.", "_tiny.") if clip.source == "pixabay" else (
        url + "?auto=compress&cs=tinysrgb&fm=jpg&fit=crop&h=640&w=360")
    try:
        r = get(url, timeout=20)
        if r.status_code == 200 and r.content[:2] == b"\xff\xd8":
            return r.content
    except requests.RequestException:
        pass
    return None


# ---- One clip for each story ----------------------------------------------------------------------

def descriptor(clip: Clip, query: str) -> dict:
    """The picture of a story: the first picture of the clip that the app will play."""
    image = M.describe("pexels", clip.poster, clip.author, clip.author_url, clip.page, clip.license,
                       "video-" + clip.uid, video=False)
    image.update(query=query, video_url=clip.sharp or clip.url, video_provider="pexels", video_credit_name=clip.author,
                 video_credit_url=clip.page, video_thumb_url=None)
    return image


def recording(clip: Clip) -> dict:
    return dict(source="wikimedia", asset_id=clip.uid, url=clip.url, poster=clip.poster, credit_name=clip.author,
                credit_text=f"{clip.author}, {clip.license}, Wikimedia Commons", credit_url=clip.page,
                license=clip.license, license_url=clip.license_url, seconds=clip.seconds,
                width=clip.width, height=clip.height)


def usable(clip: Clip) -> bool:
    return M.valid(descriptor(clip, ""))


def pick(rows, spares, sites: Sites, taken: set[str]):
    """The best clip that is still free, and the place on Pixabay that goes with it."""
    best = None
    for rank, (query, place) in enumerate(rows):
        clips = sites.pexels(query)
        if clips[place].uid in taken or not usable(clips[place]):
            continue
        others = sites.pixabay(query)
        spare = together(place, len(clips), [p for q, p in spares if q == query], len(others)) if others else None
        # A slightly worse clip is better when Pixabay fits as well: the app needs it when Pexels is full.
        cost = rank + (2.5 if others and spare is None else 0)
        if best is None or cost < best[0]:
            best = cost, query, place, spare
    return best and best[1:]


def field_rows(subject: str, sites: Sites, used: set[str], taken: set[str]):
    """The last resort: clips of the subject that were looked at by eye, see fields.py."""
    known, fresh, spares = [], [], []
    for query, good, good_spares in FIELDS.get(subject, FIELDS["Science"]):
        clips = sites.pexels(query)
        rows = [(query, p) for p, c in enumerate(clips) if c.uid in good.split()]
        rows = rows or by_words([(query, p) for p in range(len(clips)) if not barred(clips[p], query)], sites.pexels)
        known += rows
        fresh += [r for r in rows if clips[r[1]].uid not in used]
        others = sites.pixabay(query)
        spares += [(query, p) for p, c in enumerate(others) if c.uid in good_spares.split()] or by_words(
            [(query, p) for p in range(len(others)) if not barred(others[p], query)], sites.pixabay)
    return pick(fresh, spares, sites, taken) or pick(known, spares, sites, taken)


def base_id(card: dict, day: str) -> str:
    return f"SF-{day.replace('-', '')}-{card['order']}"


def story_id(card: dict, image: dict, base: str, goals: list[tuple[int, int]]) -> str:
    before = card.get("image") or {}
    if not before.get("query"):                    # a new story
        return leading_id(base, *goals)
    same = (before["query"], before.get("asset_id")) == (image["query"], image["asset_id"])
    if same and app_index(card["id"], goals[0][1]) == goals[0][0]:
        return card["id"]
    return leading_id(base, *goals, old=card["id"])


def attach(payload: dict, sites: Sites, ask=None, look=small_picture, used: set[str] = frozenset(),
           plan: dict | None = None, keep: bool = False) -> dict[str, int]:
    """Gives every story its ID, picture and search words, and a real recording if there is one.

    ask(prompt, records, schema, parts) -> {id: answer}; None or {} without a model.
    used: clips of the last weeks. plan: {order: {"query", "clip", "pixabay": [place, clips there], "real"}},
    chosen by hand. keep: stories that have a clip already and no new one in the plan stay as they are."""
    cards, day = payload["facts"], payload["date"]
    for card in cards:
        if not card.get("quality_report", {}).get("passed"):
            raise ValueError("unchecked_story")
    ask = ask or (lambda *_: {})
    plan = plan or {}
    by_hand = {i for i, c in enumerate(cards) if (plan.get(str(c["order"])) or {}).get("query")}
    kept = {i for i, c in enumerate(cards) if keep and i not in by_hand and clips_of([c])}
    wanted = ideas(cards, ask) if len(by_hand | kept) < len(cards) else {}
    options = {}
    for i, card in enumerate(cards):
        scenes = (wanted.get(i) or {}).get("scenes") or []
        if i in by_hand | kept or not scenes:
            continue
        rows, spares = shortlist(card, scenes, sites, used)
        names = dict.fromkeys(article_name(card) + wanted[i]["real"])
        real = list({c.uid: c for q in names for c in sites.commons(q)[:4]}.values())[:5]
        options[i] = Choice(rows, spares, real)
        log.info("searches for %s | %s", card["title"][:50], " / ".join(scenes))
    fits = judge(cards, options, sites, ask, look) if options else {}

    counts = {"related": 0, "field": 0, "none": 0, "real": 0, "spare": 0, "kept": len(kept)}
    taken = clips_of([cards[i] for i in kept])
    for i, card in enumerate(cards):
        if i in kept:
            continue
        hand = plan[str(card["order"])] if i in by_hand else {}
        choice = fits.get(i)
        if choice is None and i in options:       # the model did not answer
            o = options[i]
            choice = Choice(by_words(o.pexels, sites.pexels), by_words(o.pixabay, sites.pixabay), [])
        choice = choice or Choice([], [], [])
        if hand:
            q = hand["query"]
            choice.pexels = [(q, p) for p, c in enumerate(sites.pexels(q)) if c.uid == str(hand["clip"])]
            choice.pixabay = []
            choice.real = sites.commons(hand["real"])[:1] if hand.get("real") else []
        found = pick(choice.pexels, choice.pixabay, sites, taken)
        how = "related" if found else "field"
        found = found or field_rows(card["subject"], sites, used, taken)
        base = base_id(card, day)
        if found:
            query, place, spare = found
            clips = sites.pexels(query)
            clip = clips[place]
            taken.add(clip.uid)
            goals = [(place, len(clips))]
            if spare is not None:
                goals.append((spare, len(sites.pixabay(query))))
            elif how == "related" and hand.get("pixabay"):
                goals.append(tuple(hand["pixabay"]))
            image = descriptor(clip, query)
            card["id"], card["image"] = story_id(card, image, base, goals), image
            counts["spare"] += len(goals) > 1
            said = f"{query} #{place + 1}/{len(clips)} {clip.words[:60]}"
        else:                                      # no answer from Pexels: at least the right words
            how, query = "none", FIELDS.get(card["subject"], FIELDS["Science"])[0][0]
            card["id"], card["image"] = base, M.generated(M.category(card["subject"]), base)
            card["image"].update(query=query, video_url=None)
            said = query
        real = next((recording(c) for c in choice.real if valid_real(recording(c))), None)
        card["video"] = real
        counts[how] += 1
        counts["real"] += bool(real)
        card["quality_report"].setdefault("checks", {})["image"] = True
        log.info("clip %s | %s | %s | %s%s", card["subject"], card["title"][:50], how, said,
                 f" | real: {real['credit_url'].rsplit('File:', 1)[-1][:60]}" if real else "")
    for ring in payload.get("subjects") or []:
        image = next((c["image"] for c in cards if c["subject"] == ring["name"]), None)
        if image:
            ring.update(cover_url=image["url"], cover_color=image.get("avg_color"))
    log.info("clips: %s", ", ".join(f"{k} {v}" for k, v in counts.items()))
    return counts


def shown(card: dict, sites: Sites) -> Clip | None:
    """The clip that the app plays for a published story when it opens it now."""
    query = (card.get("image") or {}).get("query") or card.get("subject", "")
    clips = sites.pexels(query) or sites.pixabay(query)
    return clips[app_index(card["id"], len(clips))] if clips else None


# The app reads only these. The rest is for the checks above, and every start of the app loads the day.
KEPT = ("source", "provider", "url", "thumb_url", "credit_name", "credit_url", "license", "asset_id", "query",
        "video_url", "video_provider", "video_credit_name", "video_credit_url")


def slim(payload: dict) -> dict:
    return {**payload, "facts": [
        {**card, "image": {k: card["image"][k] for k in KEPT if card["image"].get(k) is not None}}
        for card in payload["facts"]]}


def clips_of(facts) -> set[str]:
    """The clips that these stories have shown."""
    ids = (str((f.get("image") or {}).get("asset_id") or "") for f in facts)
    return {i.removeprefix("video-") for i in ids if i.startswith("video-")}
