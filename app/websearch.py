"""Web search for time-sensitive information.

Offline-first: with no provider configured the agent gets a clear message
instead of a silent failure. Supported providers all speak simple JSON:

- tavily  https://api.tavily.com/search
- bocha   https://api.bochaai.com/v1/web-search
- serper  https://google.serper.dev/search
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx


class SearchError(RuntimeError):
    pass


@dataclass(frozen=True)
class SearchSettings:
    provider: str
    api_key: str

    @property
    def enabled(self) -> bool:
        return bool(self.provider and self.api_key)


PROVIDERS = {
    "tavily": "https://api.tavily.com/search",
    "bocha": "https://api.bochaai.com/v1/web-search",
    "serper": "https://google.serper.dev/search",
}

KEY_ALIASES = {
    "TAVILY_API_KEY": "tavily",
    "BOCHA_API_KEY": "bocha",
    "SERPER_API_KEY": "serper",
}


def resolve_search() -> SearchSettings:
    provider = (os.environ.get("NOVELBUDDY_SEARCH_PROVIDER") or "").strip().lower()
    key = (os.environ.get("NOVELBUDDY_SEARCH_API_KEY") or "").strip()
    if not provider:
        for env_key, name in KEY_ALIASES.items():
            if os.environ.get(env_key):
                provider = name
                key = key or os.environ[env_key].strip()
                break
    if not key:
        for env_key, name in KEY_ALIASES.items():
            if name == provider and os.environ.get(env_key):
                key = os.environ[env_key].strip()
                break
    if provider not in PROVIDERS:
        provider = ""
    return SearchSettings(provider=provider, api_key=key)


def _post(url: str, headers: dict[str, str], payload: dict[str, Any],
          timeout: float = 15.0) -> dict[str, Any]:
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise SearchError(f"搜索服务返回 {resp.status_code}: {resp.text[:200]}")
    try:
        return resp.json()
    except ValueError as exc:
        raise SearchError("搜索服务返回的不是 JSON") from exc


def _tavily(query: str, limit: int, key: str) -> list[dict[str, Any]]:
    data = _post(PROVIDERS["tavily"], {"Content-Type": "application/json"}, {
        "api_key": key,
        "query": query,
        "max_results": limit,
        "search_depth": "basic",
    })
    out = []
    for item in data.get("results") or []:
        out.append({
            "title": item.get("title") or "",
            "url": item.get("url") or "",
            "snippet": (item.get("content") or "")[:400],
            "date": item.get("published_date") or "",
        })
    return out


def _bocha(query: str, limit: int, key: str) -> list[dict[str, Any]]:
    data = _post(
        PROVIDERS["bocha"],
        {"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        {"query": query, "count": limit, "summary": True},
    )
    pages = (((data.get("data") or {}).get("webPages") or {}).get("value") or [])
    out = []
    for item in pages[:limit]:
        out.append({
            "title": item.get("name") or item.get("title") or "",
            "url": item.get("url") or "",
            "snippet": (item.get("snippet") or item.get("summary") or "")[:400],
            "date": item.get("datePublished") or item.get("dateLastCrawled") or "",
        })
    return out


def _serper(query: str, limit: int, key: str) -> list[dict[str, Any]]:
    data = _post(
        PROVIDERS["serper"],
        {"Content-Type": "application/json", "X-API-KEY": key},
        {"q": query, "num": limit},
    )
    out = []
    for item in (data.get("organic") or [])[:limit]:
        out.append({
            "title": item.get("title") or "",
            "url": item.get("link") or "",
            "snippet": (item.get("snippet") or "")[:400],
            "date": item.get("date") or "",
        })
    return out


def search(query: str, limit: int = 5) -> list[dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []
    settings = resolve_search()
    if not settings.enabled:
        raise SearchError("未配置联网搜索服务")
    limit = max(1, min(8, int(limit or 5)))
    if settings.provider == "tavily":
        return _tavily(query, limit, settings.api_key)
    if settings.provider == "bocha":
        return _bocha(query, limit, settings.api_key)
    if settings.provider == "serper":
        return _serper(query, limit, settings.api_key)
    raise SearchError(f"不支持的搜索服务：{settings.provider}")
