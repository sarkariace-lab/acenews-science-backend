from factbot import guarded as G
from types import SimpleNamespace as Obj
from unittest.mock import Mock


def test_card():
    pool = [
        Obj(
            category="Science",
            article=Obj(title="Marine lab releases data on reef damage"),
        )
    ]
    raw = [
        "The island research centre examined the condition of sixty shallow reefs during May. Surveys recorded a fall in pollution along the western coast."
    ]
    f = dict(
        who=["Island Centre"],
        what=["lower pollution", "reef survey"],
        when=["May"],
        where=["western coast"],
        numbers=[],
        named_entities=[],
    )
    ask = Mock(
        side_effect=[
            {0: dict(facts=f)},
            {
                0: dict(
                    title="May reef survey finds cleaner waters",
                    fact="Pollution levels fell near reefs on the western coast.",
                    why_it_matters="Common Prelims theme.",
                )
            },
        ]
    )
    cards = G.rewrite(pool, raw, ask)
    assert ask.call_args.args[1] == [dict(id=0, facts=f)]
    assert cards[0]["key_takeaway"] is None
    assert G.rewrite(pool, ["Upgrade and Unlock Premium Stories"], ask) == [None]


def test_media(monkeypatch):
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    payload = dict(
        facts=[
            dict(
                id="A", subject="Science", quality_report={"passed": True, "checks": {}}
            )
        ],
        subjects=[dict(name="Science")],
    )
    G.attach(payload, None)
    assert payload["facts"][0]["video"] is None
    assert G.M.valid(payload["facts"][0]["image"])
    assert payload["subjects"][0]["cover_url"] == payload["facts"][0]["image"]["url"]


def test_registry(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "fixture@example.org")
    db, blocks, cfg, sources, c = G.prepare(
        None,
        None,
        "today",
        [
            dict(url="https://example.org", name="A"),
            dict(url="https://bad.example", name="B", blocked=True),
        ],
    )
    assert list(cfg) == ["A"] and "bad.example" not in c.hosts
    assert not G.allowed(
        set(G.S.keys("https://example.org/1", "A")),
        Obj(link="https://example.org/1", source="A"),
    )

def test_daily_run_is_guarded(monkeypatch):
    from factbot import pipeline
    from factbot.config import Settings
    from factbot.store import MemoryStore
    from factbot.sources import Article
    monkeypatch.setenv("CONTACT_EMAIL","fixture@example.org")
    monkeypatch.delenv("PEXELS_API_KEY",raising=False)
    monkeypatch.setattr(pipeline,"fetch_all",lambda *a:[])
    story=Article("Island lab announces annual survey","https://en.wikipedia.org/wiki/Example","A synthetic research team observed several reefs and reported lower pollution after reviewing the results in May.",None,"Wikipedia",1.0,subject="Science",evergreen=True)
    monkeypatch.setattr(pipeline.evergreen,"fetch_evergreen",lambda *a,**kw:[story])
    ask=Mock(side_effect=[{0:{"facts":dict(who=["Island Centre"],what=["reef research","lower pollution"],where=["western coast"],when=["May"],numbers=[],named_entities=[])}},{0:dict(title="May reef survey finds cleaner waters",fact="Pollution levels fell near reefs on the western coast.",why_it_matters="")}])
    monkeypatch.setattr(G,"generate",ask)
    store=MemoryStore()
    payload=pipeline.run(Settings(min_facts=1,gemini_api_key="fixture"),store,"2026-11-11")
    assert payload and store.exists("2026-11-11")
    assert payload["facts"][0]["image"]["source"]=="generated"
    assert payload["facts"][0]["image"]["video_url"] is None
    assert payload["facts"][0]["quality_report"]["passed"]

def test_takedown_applies_across_source_sections():
    key=G.S.keys("https://example.org/a","The Hindu")[1]
    assert G.S.blocked({key},"https://example.org/b","The Hindu Science")


def test_fact_phrases_may_keep_the_sources_numbers():
    """Facts keep exact numbers from the source; only the card text is checked for copying."""
    pool = [Obj(category="Science", article=Obj(title="Polar data review published"))]
    raw = ["Arctic sea ice covered 27.3 million square kilometers in March, the satellite survey "
           "by the National Snow Centre found during the annual review of polar data."]
    f = dict(who=["National Snow Centre"], what=["Arctic sea ice extent measured"], when=["March"],
             where=["Arctic"], numbers=["27.3 million square kilometers"], named_entities=[])
    ask = Mock(side_effect=[
        {0: dict(facts=f)},
        {0: dict(title="Satellite survey maps the extent of Arctic ice",
                 fact="In March, Arctic ice spread over 27.3 million sq km, the National Snow Centre found.",
                 why_it_matters="")},
    ])
    cards = G.rewrite(pool, raw, ask)
    assert cards[0] and cards[0]["fact"].startswith("In March")


def test_article_text_falls_back_to_the_rss_summary():
    from collections import Counter
    summary = "The ministry approved a new research station near the Antarctic coast for long term climate study."
    article = Obj(evergreen=False, source="Paper", link="https://paper.example/a", summary=summary)
    configs = {"Paper": {"fetch_mode": "full_text"}}
    page = "<html><article>" + "<p>The ministry approved a polar research station near the coast. " \
           "It will study ice, winds and ocean heat over ten years with new instruments.</p>" * 3 + "</article></html>"

    failures = Counter()
    blocked = Obj(get=Mock(side_effect=ValueError("restricted")))
    assert G.article_text(article, blocked, configs, failures) == summary
    assert sum(failures.values()) == 1
    thin = Obj(get=Mock(return_value=Obj(text="<html><p>Short note.</p></html>")))
    assert G.article_text(article, thin, configs, failures) == summary
    full = Obj(get=Mock(return_value=Obj(text=page)))
    assert "ocean heat" in G.article_text(article, full, configs, failures)
    assert G.article_text(article, full, {"Paper": {"fetch_mode": "rss_summary"}}, failures) == summary


def test_wikimedia_api_is_not_held_to_robots_txt(monkeypatch):
    import pytest
    from acenews import fetch as F
    monkeypatch.setenv("CONTACT_EMAIL", "bot@example.com")
    monkeypatch.setattr(F.C, "DELAY", 0)
    robots = "User-agent: *\nDisallow: /w/\nDisallow: /api/\n"

    def raw(self, url, delay):
        text = robots if url.endswith("/robots.txt") else "{}"
        return Obj(status_code=200, text=text, is_redirect=False, encoding="utf-8")

    monkeypatch.setattr(F.Crawler, "raw", raw)
    crawl = F.Crawler({"en.wikipedia.org"})
    assert crawl.get("https://en.wikipedia.org/api/rest_v1/page/summary/Lok_Sabha").text == "{}"
    assert crawl.get("https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/12/23").text == "{}"
    with pytest.raises(ValueError, match="robots_denied"):
        crawl.get("https://en.wikipedia.org/w/index.php?title=Lok_Sabha")


def test_a_busy_gemini_model_falls_back_to_the_next():
    from factbot import ai
    busy = Obj(status_code=503, ok=False)
    good = Obj(status_code=200, ok=True,
               json=lambda: {"candidates": [{"content": {"parts": [{"text": '[{"id": 0}]'}]}}]})
    session = Obj(post=Mock(side_effect=[busy, good]))
    settings = Obj(gemini_model="model-a", gemini_api_key="test")
    assert ai.send_payload({}, settings, session) == [{"id": 0}]
    assert session.post.call_count == 2
