from app import tools, websearch

ENV_KEYS = (
    "NOVELBUDDY_SEARCH_PROVIDER",
    "NOVELBUDDY_SEARCH_API_KEY",
    "TAVILY_API_KEY",
    "BOCHA_API_KEY",
    "SERPER_API_KEY",
)


def _clear(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_resolve_search_disabled(monkeypatch):
    _clear(monkeypatch)
    assert websearch.resolve_search().enabled is False


def test_resolve_search_from_alias(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("TAVILY_API_KEY", "tv")
    settings = websearch.resolve_search()
    assert (settings.provider, settings.api_key, settings.enabled) == ("tavily", "tv", True)


def test_tavily_normalizes(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVELBUDDY_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("NOVELBUDDY_SEARCH_API_KEY", "k")
    monkeypatch.setattr(websearch, "_post", lambda *a, **kw: {"results": [
        {"title": "榜单", "url": "https://x", "content": "内容", "published_date": "2026-01-02"},
    ]})
    out = websearch.search("网文榜单")
    assert out == [{
        "title": "榜单", "url": "https://x", "snippet": "内容", "date": "2026-01-02",
    }]


def test_bocha_and_serper_normalize(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVELBUDDY_SEARCH_PROVIDER", "bocha")
    monkeypatch.setenv("NOVELBUDDY_SEARCH_API_KEY", "k")
    monkeypatch.setattr(websearch, "_post", lambda *a, **kw: {"data": {"webPages": {"value": [
        {"name": "B", "url": "https://b", "snippet": "S", "datePublished": "2026"},
    ]}}})
    assert websearch.search("q")[0]["title"] == "B"

    monkeypatch.setenv("NOVELBUDDY_SEARCH_PROVIDER", "serper")
    monkeypatch.setattr(websearch, "_post", lambda *a, **kw: {"organic": [
        {"title": "G", "link": "https://g", "snippet": "S", "date": "2026"},
    ]})
    assert websearch.search("q")[0]["url"] == "https://g"


def test_web_search_tool_without_config(monkeypatch):
    _clear(monkeypatch)
    out = tools.web_search("今天的网文榜单")
    assert "没有配置联网搜索" in out


def test_web_search_tool_formats_results(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("NOVELBUDDY_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("NOVELBUDDY_SEARCH_API_KEY", "k")
    monkeypatch.setattr(websearch, "_post", lambda *a, **kw: {"results": [
        {"title": "T", "url": "https://x", "content": "S"},
    ]})
    out = tools.web_search("q")
    assert "https://x" in out
    assert "T" in out
    assert "必须给出链接" in out
