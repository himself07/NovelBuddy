"""LLM access.

Only OpenAI-compatible chat/embeddings endpoints are used. That covers
OpenAI, DeepSeek, DashScope (compatible mode), Moonshot, Zhipu, SiliconFlow,
Ollama and any self-hosted gateway, which is what most Chinese web-novel
teams actually run.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

import httpx

from . import usage
from .config import (
    EmbeddingSettings,
    LLMSettings,
    resolve_embedding,
    resolve_llm,
    resolve_role,
)


class LLMUnavailable(RuntimeError):
    pass


class LLMError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


def _env_float(name: str, default: float, minimum: float) -> float:
    try:
        return max(minimum, float(os.environ.get(name, "") or default))
    except ValueError:
        return default


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(maximum, int(os.environ.get(name, "") or default)))
    except ValueError:
        return default


def request_timeout() -> float:
    return _env_float("NOVELBUDDY_LLM_TIMEOUT", 90.0, 5.0)


def max_retries() -> int:
    return _env_int("NOVELBUDDY_LLM_RETRIES", 2, 0, 5)


def _retry_delay(attempt: int, exc: LLMError) -> float:
    base = _env_float("NOVELBUDDY_LLM_BACKOFF", 1.5, 0.1)
    delay = min(15.0, base * (2 ** max(0, attempt - 1)))
    if exc.status == 429:
        delay = min(15.0, max(delay, 5.0))
    return delay


_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(request_timeout(), connect=10.0))
    return _client


async def aclose() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


async def _post(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float,
) -> httpx.Response:
    try:
        return await asyncio.wait_for(
            get_client().post(url, headers=headers, json=payload, timeout=timeout),
            timeout=timeout + 5.0,
        )
    except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
        raise LLMError(f"模型请求超时（{timeout:.0f}s）", retryable=True) from exc
    except httpx.HTTPError as exc:  # network layer
        raise LLMError(f"模型请求失败：{exc}", retryable=True) from exc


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
    timeout = request_timeout()
    retries = max_retries()
    attempts = 0
    while True:
        attempts += 1
        try:
            resp = await _post(
                url, headers=_headers(settings), payload=payload, timeout=timeout
            )
            if resp.status_code >= 400:
                if json_mode and resp.status_code in (400, 422):
                    payload.pop("response_format", None)
                    json_mode = False
                    resp = await _post(
                        url, headers=_headers(settings), payload=payload, timeout=timeout
                    )
                if resp.status_code >= 400:
                    detail = resp.text[:400]
                    retryable = (
                        resp.status_code in (408, 409, 425, 429)
                        or resp.status_code >= 500
                    )
                    raise LLMError(
                        f"模型返回 {resp.status_code}: {detail}",
                        retryable=retryable,
                        status=resp.status_code,
                    )
            try:
                data = resp.json()
            except ValueError as exc:
                raise LLMError("模型返回的不是合法 JSON", retryable=True) from exc
            try:
                content = data["choices"][0]["message"].get("content") or ""
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError(f"模型返回格式异常：{str(data)[:300]}") from exc
            break
        except LLMError as exc:
            if not exc.retryable or attempts > retries:
                raise
            await asyncio.sleep(_retry_delay(attempts, exc))

    raw_usage = data.get("usage") or {}
    prompt_tokens = (
        raw_usage.get("prompt_tokens")
        or raw_usage.get("input_tokens")
        or sum(len(str(m.get("content") or "")) for m in messages)
    )
    completion_tokens = (
        raw_usage.get("completion_tokens")
        or raw_usage.get("output_tokens")
        or usage.estimate_tokens(content)
    )
    usage.record(settings.model, prompt_tokens, completion_tokens, kind="chat")
    return content


async def chat_role(role: str, messages: list[dict[str, Any]], **kwargs: Any) -> str:
    """Chat with the model routed to a task role (triage/card/story/review)."""
    return await chat(messages, settings=resolve_role(role), **kwargs)


async def embed(
    texts: list[str],
    *,
    settings: EmbeddingSettings | None = None,
) -> list[list[float]] | None:
    emb = settings or resolve_embedding()
    if not emb.enabled:
        return None
    url = emb.base_url.rstrip("/") + "/embeddings"
    headers = {
        "Authorization": f"Bearer {emb.api_key}",
        "Content-Type": "application/json",
    }

    def payload_for(value: str | list[str]) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": emb.model, "input": value}
        if emb.dim:
            payload["dimensions"] = emb.dim
        return payload

    async def request(value: str | list[str]) -> list[list[float]] | None:
        timeout = request_timeout()
        for attempt in range(2):
            try:
                resp = await asyncio.wait_for(
                    get_client().post(
                        url, headers=headers, json=payload_for(value), timeout=timeout
                    ),
                    timeout=timeout + 5.0,
                )
            except (asyncio.TimeoutError, httpx.TimeoutException, httpx.HTTPError):
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                return None
            if resp.status_code >= 400:
                return None
            break
        try:
            data = resp.json()
            items = sorted(data["data"], key=lambda x: x.get("index", 0))
            raw = data.get("usage") or {}
            count = raw.get("prompt_tokens") or raw.get("total_tokens")
            if not count:
                values = value if isinstance(value, list) else [value]
                count = sum(len(str(v)) for v in values)
            usage.record(emb.model, count, 0, kind="embedding")
            return [item["embedding"] for item in items]
        except (KeyError, TypeError, ValueError):
            return None

    vectors = await request(texts)
    if vectors is not None and len(vectors) == len(texts):
        return vectors
    # Some gateways (including GLM variants) reject batch input; retry singly.
    if len(texts) > 1:
        out: list[list[float]] = []
        for text in texts:
            one = await request(text)
            if not one:
                return None
            out.extend(one)
        return out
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


def parse_json_object(text: str) -> dict[str, Any]:
    """Tolerate fences/prose around a JSON object; [] falls back to {}."""
    if not text:
        return {}
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
