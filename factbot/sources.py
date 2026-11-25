"""Download RSS/Atom feeds and turn them into Article objects."""
from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

try:  # defusedxml protects against malicious XML from third-party feeds
    from defusedxml import ElementTree as ET
except ImportError:  # pragma: no cover
    from xml.etree import ElementTree as ET

from .config import USER_AGENT

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[A-Za-z/!][^>]*>")  # real tags only, so "<5 crore" survives
_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.I | re.S)
_WS_RE = re.compile(r"\s+")
_BARE_AMP_RE = re.compile(r"&(?!(?:[A-Za-z][A-Za-z0-9]*|#\d+|#[xX][0-9A-Fa-f]+);)")
_BAD_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_XML_ENC_RE = re.compile(r"^(<\?xml[^>]*?)\s+encoding=[\"'][^\"']*[\"']")

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}


@dataclass
class Article:
    title: str
    link: str
    summary: str
    published: datetime | None
    source: str
    weight: float = 1.0
    subject: str | None = None   # forced subject (evergreen items) or a feed's hint
    evergreen: bool = False      # True = static reference topic, not a news item


def clean_text(raw: str) -> str:
    raw = _SCRIPT_RE.sub(" ", raw or "")
    raw = _TAG_RE.sub(" ", raw)
    raw = html.unescape(raw)
    return _WS_RE.sub(" ", raw).strip()


# Paywall / login / cookie / share-button text that sites put into pages and feeds.
# It must never become a "fact" (e.g. "Subscribed with another email? Logout and Login ...").
_BOILERPLATE_RE = re.compile(
    r"subscribed with another email|logout and login|log in to (read|continue)|login to (read|continue)|"
    r"sign in to (read|continue)|sign up to (read|continue)|subscribe to (read|continue|our|the)|"
    r"already a subscriber|subscribers? only|to continue reading|continue reading|"
    r"read more|click here|accept (all )?cookies|we use cookies|privacy policy|terms of (use|service)|"
    r"all rights reserved|follow us on|download the app|sign up for (our|the) newsletter|"
    r"share this (article|story)|this content is (only )?for|already registered|"
    r"enable javascript|ad blocker|adblock",
    re.I,
)
_BOILERPLATE_MAX_LEN = 220   # real article paragraphs are longer; page chrome is short


def is_boilerplate(text: str) -> bool:
    """True for short snippets of page chrome (paywall, login, cookie banners, share buttons)."""
    text = (text or "").strip()
    return bool(text) and len(text) < _BOILERPLATE_MAX_LEN and bool(_BOILERPLATE_RE.search(text))


def _usable_summary(text: str) -> str:
    return "" if is_boilerplate(text) else text


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child_text(el, *names: str) -> str:
    for child in el:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _link(el) -> str:
    for child in el:
        if _local(child.tag) != "link":
            continue
        href = child.attrib.get("href")
        if href and child.attrib.get("rel", "alternate") == "alternate":
            return href.strip()
        if child.text and child.text.strip():
            return child.text.strip()
    return ""


def _parse_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _sanitize_xml(data: bytes) -> bytes:
    """Repair the usual feed mistakes: bare '&' and control characters."""
    text = data.decode("utf-8", errors="replace")
    text = _XML_ENC_RE.sub(r"\1", text)
    text = _BAD_CHARS_RE.sub("", text)
    text = _BARE_AMP_RE.sub("&amp;", text)
    return text.encode("utf-8")


_ITEM_RE = re.compile(r"<(item|entry)\b[^>]*>(.*?)</\1>", re.I | re.S)
_CDATA_RE = re.compile(r"^<!\[CDATA\[(.*?)\]\]>$", re.S)


def _loose_tag(block: str, *names: str) -> str:
    for name in names:
        m = re.search(rf"<{re.escape(name)}\b[^>]*>(.*?)</{re.escape(name)}>", block, re.I | re.S)
        if m and m.group(1).strip():
            value = m.group(1).strip()
            cdata = _CDATA_RE.match(value)
            return cdata.group(1) if cdata else html.unescape(value)
    return ""


def _loose_link(block: str) -> str:
    m = re.search(r"<link\b[^>]*\bhref=[\"']([^\"']+)[\"']", block, re.I)
    if m:
        return m.group(1).strip()
    return clean_text(_loose_tag(block, "link"))


def _parse_loose(text: str, source_name: str, weight: float) -> list[Article]:
    """Last resort for badly broken feeds: pull fields out with regexes, no XML parser."""
    articles: list[Article] = []
    for m in _ITEM_RE.finditer(text):
        block = m.group(2)
        title = clean_text(_loose_tag(block, "title"))
        link = _loose_link(block)
        if not title or not link:
            continue
        summary = _usable_summary(clean_text(_loose_tag(block, "description", "summary", "content:encoded", "content")))
        published = _parse_date(_loose_tag(block, "pubDate", "published", "updated", "dc:date"))
        articles.append(Article(title, link, summary, published, source_name, weight))
    log.info("source %s: XML was broken, recovered %d items with the loose parser",
             source_name, len(articles))
    return articles


def parse_feed(xml_bytes: bytes, source_name: str, weight: float = 1.0) -> list[Article]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        try:
            root = ET.fromstring(_sanitize_xml(xml_bytes))  # retry once after repair
        except ET.ParseError:
            return _parse_loose(xml_bytes.decode("utf-8", errors="replace"), source_name, weight)
    articles: list[Article] = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        title = clean_text(_child_text(el, "title"))
        link = _link(el)
        if not title or not link:
            continue
        summary = _usable_summary(clean_text(_child_text(el, "description", "summary", "encoded", "content")))
        published = _parse_date(_child_text(el, "pubDate", "published", "updated", "date"))
        articles.append(Article(title, link, summary, published, source_name, weight))
    return articles


def fetch_feed(source: dict, session: requests.Session, timeout: int) -> list[Article]:
    # Some sites (e.g. PIB) reject non-browser clients; opt in per source in sources.json.
    headers = BROWSER_HEADERS if source.get("browser_headers") else None
    resp = session.get(source["url"], timeout=timeout, headers=headers)
    resp.raise_for_status()
    articles = parse_feed(resp.content, source["name"], float(source.get("weight", 1.0)))
    hint = source.get("subject")  # optional: a feed that is mostly about one subject
    if hint:
        for a in articles:
            a.subject = hint
    return articles


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})
    return s


def fetch_all(
    sources: list[dict],
    session: requests.Session,
    timeout: int,
    max_age_days: int,
    now: datetime | None = None,
) -> list[Article]:
    """Fetch every source. One broken feed never stops the run."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    out: list[Article] = []
    for source in sources:
        try:
            items = fetch_feed(source, session, timeout)
        except Exception as exc:  # noqa: BLE001 - we want to survive anything here
            log.warning("source %s failed: %s", source["name"], exc)
            continue
        fresh = [a for a in items if a.published is None or a.published >= cutoff]
        log.info("source %s: %d items (%d fresh)", source["name"], len(items), len(fresh))
        out.extend(fresh)
    return out


def check_sources(sources: list[dict], session: requests.Session, timeout: int) -> None:
    """Print the health of each feed (used by `python main.py --check-sources`)."""
    for source in sources:
        try:
            items = fetch_feed(source, session, timeout)
            print(f"OK    {source['name']:<20} {len(items):>3} items")
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL  {source['name']:<20} {exc}")


def fetch_body(url: str, session: requests.Session, timeout: int, limit: int = 3000) -> str:
    """Best-effort article text so the AI has more than a 2-line RSS summary."""
    try:
        from bs4 import BeautifulSoup

        resp = session.get(url, timeout=timeout)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "aside", "form"]):
            tag.decompose()
        scope = soup.find("article") or soup
        paragraphs = [clean_text(p.get_text(" ")) for p in scope.find_all("p")]
        text = " ".join(p for p in paragraphs if len(p) > 60 and not is_boilerplate(p))
        return text[:limit]
    except Exception as exc:  # noqa: BLE001
        log.info("body fetch failed for %s: %s", url, exc)
        return ""
