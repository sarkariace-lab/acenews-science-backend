from factbot import guarded as G
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest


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
    ask=Mock(side_effect=[{0:{"facts":dict(who=["Island Centre"],what=["reef research","lower pollution"],where=["western coast"],when=["May"],numbers=[],named_entities=[])}},{0:dict(title="May reef survey finds cleaner waters",fact="Pollution levels fell near reefs on the western coast.",why_it_matters="")},{},{},{}])       # no answer when the story is compared with its source, nor for its clip
    monkeypatch.setattr(G,"generate",ask)
    store=MemoryStore()
    payload=pipeline.run(Settings(min_facts=1,gemini_api_key="fixture"),store,"2026-11-11")
    assert payload and store.exists("2026-11-11")
    assert payload["facts"][0]["image"]["source"]=="generated"
    assert payload["facts"][0]["image"]["video_url"] is None
    assert payload["facts"][0]["image"]["query"] == "laboratory chemistry"  # without a key the app still gets good words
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


def test_generate_asks_for_a_schema_and_waits_when_gemini_is_busy(monkeypatch):
    from factbot import ai
    monkeypatch.setattr(G, "BUSY_WAITS", (0, 0))
    sent = []

    def send(payload, settings, session, careful):
        sent.append(payload)
        if len(sent) < 3:
            raise RuntimeError("No Gemini model worked: a=HTTP 503")
        return [{"id": 0, "title": "x"}, {"id": "1"}]

    monkeypatch.setattr(ai, "send_payload", send)
    out = G.generate(Obj(), None, "prompt", [{"id": 0}], G.CARD_SCHEMA)
    assert out == {0: {"id": 0, "title": "x"}}
    assert len(sent) == 3
    assert sent[0]["generationConfig"]["responseSchema"] == {"type": "ARRAY", "items": G.CARD_SCHEMA}

    sent.clear()
    monkeypatch.setattr(ai, "send_payload", Mock(side_effect=RuntimeError("Gemini HTTP 400 on a")))
    assert G.generate(Obj(), None, "prompt", [{"id": 0}]) == {}  # a bad request is not retried


def test_flat_extraction_replies_are_accepted():
    f = dict(who=["Island Centre"], what=["lower pollution", "reef survey"], when=["May"],
             where=["western coast"], numbers=[], named_entities=[])
    assert G.facts_of({"id": 0, **f}) == f
    assert G.facts_of({"id": 0, "facts": f}) == f
    assert G.facts_of({"id": 0, "who": []}) is None


def test_the_model_that_answered_is_asked_first(monkeypatch):
    from factbot import ai
    settings = Obj(gemini_model="model-a")
    monkeypatch.setattr(ai, "_working", None)
    assert ai._model_chain(settings)[0] == "model-a"
    monkeypatch.setattr(ai, "_working", ai.MODEL_FALLBACKS[1])
    chain = ai._model_chain(settings)
    assert chain[0] == ai.MODEL_FALLBACKS[1] and "model-a" in chain and len(chain) == len(set(chain))


def test_a_built_title_must_start_with_a_name():
    pool = [Obj(category="Polity", article=Obj(title="Commission notice published"))]
    raw = ["Many applicants sought posts as recruiting officers in the services in 2023 through a long "
           "written examination held by the national commission across several cities."]
    f = dict(who=["applicants"], what=["recruiting officers for services"], when=["2023"],
             where=[], numbers=["2023"], named_entities=[])
    bad = {0: dict(title="x", fact="In 2023 many applicants competed for officer posts in the services.",
                   why_it_matters="")}
    ask = Mock(side_effect=[{0: dict(facts=f)}, bad, bad, bad])
    assert G.rewrite(pool, raw, ask) == [None]
    from acenews import editor as E  # without the check this built title would be published
    assert E.template(f, E.Guard(pool[0].article.title, raw[0]), 60).startswith("applicants")


def test_the_reserve_model_answers_when_the_others_are_used_up(monkeypatch):
    from factbot import ai
    now = [1000.0]
    monkeypatch.setattr(ai.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(ai.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(ai, "_working", None)
    monkeypatch.setattr(ai, "_minute", [])
    monkeypatch.setattr(ai, "_spent", 0.0)
    asked = []

    class Reply:
        text = ""

        def __init__(self, status, data=None):
            self.status_code, self.data, self.ok = status, data, status == 200

        def json(self):
            return self.data

    class Session:
        answers = [503, 200, 200, 200]

        def post(self, url, timeout, json, headers):
            if ai.RESERVE not in url:
                return Reply(429)
            asked.append((now[0], json))
            now[0] += 100
            status = self.answers.pop(0) if self.answers else 503
            return Reply(status, {"candidates": [{"content": {"parts": [
                {"text": "thinking", "thought": True}, {"text": '[{"id": 1}]'}]}}]})

    settings = Obj(gemini_model="model-a", gemini_api_key="test")
    ask = lambda text, **more: ai.send_payload({"contents": [{"parts": [{"text": text}]}],          # noqa: E731
                                                "generationConfig": {"temperature": 0.2, **more}}, settings, Session())
    assert ask("hello", mediaResolution="MEDIA_RESOLUTION_MEDIUM") == [{"id": 1}] and len(asked) == 2
    config = asked[-1][1]["generationConfig"]
    assert config["thinkingConfig"] == {"thinkingLevel": "minimal"} and "mediaResolution" not in config
    # two long questions do not reach it within the same minute
    before = len(asked)
    ask("x" * 40000), ask("y" * 40000)
    assert asked[before + 1][0] - asked[before][0] >= 61
    # a question that is too long for it is not sent, and at some time the run has to end
    with pytest.raises(RuntimeError):
        ask("z" * 80000)
    monkeypatch.setattr(ai, "_spent", ai.RESERVE_BUDGET + 1.0)
    count = len(asked)
    with pytest.raises(RuntimeError):
        ask("hello")
    assert len(asked) == count


def test_pictures_go_with_the_question(monkeypatch):
    sent = []
    monkeypatch.setattr(G.ai, "send_payload", lambda payload, *_: sent.append(payload) or [{"id": 0}])
    assert G.generate(None, None, "Which?", [{"id": 0}], parts=[{"text": "Clip 1"}, {"inline_data": {}}]) == {0: {"id": 0}}
    assert len(sent[0]["contents"][0]["parts"]) == 3 and sent[0]["generationConfig"]["mediaResolution"] == "MEDIA_RESOLUTION_MEDIUM"
    G.generate(None, None, "Which?", [{"id": 0}])
    assert "mediaResolution" not in sent[1]["generationConfig"]
