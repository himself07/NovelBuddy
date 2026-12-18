"""Embedding access.

Semantic embeddings are used when an embedding model is configured; the local
hashing vector remains only as an offline fallback. Extraction uses this for
cross-book deduplication, retrieval uses it for deep recall.
"""

from __future__ import annotations

from typing import Any

import httpx

from . import llm
from .config import resolve_embedding
from .textproc import EMBED_DIM, local_embedding

LOCAL_MODEL = "local-hash-384"


def active_model() -> str:
    return resolve_embedding().model or LOCAL_MODEL


def is_local(model: str) -> bool:
    return not model or model == LOCAL_MODEL


async def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    """Batch embed with the configured semantic model, else local fallback."""
    texts = [t or "" for t in texts]
    emb = resolve_embedding()
    if texts and emb.enabled:
        try:
            vectors = await llm.embed(texts, settings=emb)
            if vectors and len(vectors) == len(texts):
                return vectors, emb.model
        except Exception:
            pass
    return [local_embedding(t, EMBED_DIM) for t in texts], LOCAL_MODEL


def embed_query_sync(text: str) -> tuple[list[float], str]:
    """Sync query embedding for the sync retrieval layer."""
    emb = resolve_embedding()
    if text and emb.enabled:
        try:
            url = emb.base_url.rstrip("/") + "/embeddings"
            payload = {"model": emb.model, "input": text}
            if emb.dim:
                payload["dimensions"] = emb.dim
            with httpx.Client(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
                resp = client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {emb.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if resp.status_code < 400:
                data = resp.json()
                items = sorted(data["data"], key=lambda x: x.get("index", 0))
                return items[0]["embedding"], emb.model
        except Exception:
            pass
    return local_embedding(text, EMBED_DIM), LOCAL_MODEL


async def health() -> dict[str, Any]:
    """Probe the configured embedding endpoint without exposing the key."""
    emb = resolve_embedding()
    out: dict[str, Any] = {
        "model": emb.model,
        "base_url": emb.base_url,
        "has_key": bool(emb.api_key),
        "dim": emb.dim,
    }
    if not emb.enabled:
        out["status"] = "disabled"
        return out
    payload: dict[str, Any] = {"model": emb.model, "input": "你好"}
    if emb.dim:
        payload["dimensions"] = emb.dim
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
            resp = await client.post(
                emb.base_url.rstrip("/") + "/embeddings",
                headers={
                    "Authorization": f"Bearer {emb.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        out["status_code"] = resp.status_code
        if resp.status_code < 400:
            data = resp.json()
            out["status"] = "ok"
            out["vector_dim"] = len(data["data"][0]["embedding"])
        else:
            out["status"] = "error"
            out["message"] = resp.text[:200]
    except Exception as exc:  # network layer
        out["status"] = "error"
        out["message"] = str(exc)[:200]
    return out
