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
