"""LLM access.

Only OpenAI-compatible chat/embeddings endpoints are used. That covers
OpenAI, DeepSeek, DashScope (compatible mode), Moonshot, Zhipu, SiliconFlow,
Ollama and any self-hosted gateway, which is what most Chinese web-novel
teams actually run.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from .config import LLMSettings, resolve_llm


class LLMUnavailable(RuntimeError):
    pass


class LLMError(RuntimeError):
    pass


_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0))
    return _client


async def aclose() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def _headers(settings: LLMSettings) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.api_key}",
        "Content-Type": "application/json",
    }


async def chat(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.3,
    max_tokens: int = 2400,
    json_mode: bool = False,
    settings: LLMSettings | None = None,
) -> str:
    settings = settings or resolve_llm()
    if not settings.enabled:
        raise LLMUnavailable("No LLM configured")

    payload: dict[str, Any] = {
        "model": settings.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    url = settings.base_url.rstrip("/") + "/chat/completions"
    try:
        resp = await get_client().post(url, headers=_headers(settings), json=payload)
    except httpx.HTTPError as exc:  # network layer
        raise LLMError(f"模型请求失败：{exc}") from exc
    if resp.status_code >= 400:
        if json_mode and resp.status_code in (400, 422):
            payload.pop("response_format", None)
            resp = await get_client().post(url, headers=_headers(settings), json=payload)
        if resp.status_code >= 400:
            detail = resp.text[:400]
            raise LLMError(f"模型返回 {resp.status_code}: {detail}")
    data = resp.json()
    try:
        return data["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"模型返回格式异常：{str(data)[:300]}") from exc


async def embed(
    texts: list[str],
    *,
    settings: LLMSettings | None = None,
) -> list[list[float]] | None:
    settings = settings or resolve_llm()
    if not settings.enabled or not settings.embed_model:
        return None
    url = settings.embed_base_url.rstrip("/") + "/embeddings"
    payload = {"model": settings.embed_model, "input": texts}
    try:
        resp = await get_client().post(
            url,
            headers={
                "Authorization": f"Bearer {settings.embed_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code >= 400:
            return None
        data = resp.json()
        items = sorted(data["data"], key=lambda x: x.get("index", 0))
        return [item["embedding"] for item in items]
    except Exception:
        return None


def parse_json_array(text: str) -> list[dict[str, Any]]:
    """Tolerate code fences and stray prose around a JSON array."""
    if not text:
        return []
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        for key in ("beats", "data", "items", "result"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        return []
    return [x for x in data if isinstance(x, dict)]
