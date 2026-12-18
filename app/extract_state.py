"""Resumable extraction checkpoints.

Each extraction run persists completed chapters, stage flags and token usage
after every unit of work. A retry or a server restart can then continue from
the last checkpoint instead of paying for the same chapters again.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import config, db

PROMPT_VERSION = "2026-12-17.1"


def signature_for(text: str, use_llm: bool) -> str:
    roles = []
    for role in ("card", "character", "triage", "story", "review", "summary"):
        try:
            roles.append(config.role_model(role))
        except Exception:
            roles.append("")
    try:
        embed_model = config.resolve_embedding().model
    except Exception:
        embed_model = ""
    parts = [
        PROMPT_VERSION,
        hashlib.sha256((text or "").encode("utf-8")).hexdigest(),
        "llm" if use_llm else "rule",
        *roles,
        embed_model,
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _load_row(novel_id: str) -> dict[str, Any] | None:
    with db.db() as conn:
        row = conn.execute(
            "SELECT novel_id, signature, data FROM extract_checkpoints WHERE novel_id=?",
            (novel_id,),
        ).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["data"] or "{}")
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"signature": row["signature"], "data": data}


def load(novel_id: str, signature: str) -> dict[str, Any] | None:
    row = _load_row(novel_id)
    if not row or row["signature"] != signature:
        return None
    return row["data"]


def peek(novel_id: str) -> dict[str, Any] | None:
    row = _load_row(novel_id)
    return row["data"] if row else None


def save(novel_id: str, signature: str, data: dict[str, Any]) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    now = db.now()
    with db.db() as conn:
        conn.execute(
            """INSERT INTO extract_checkpoints(novel_id, signature, data, created_at, updated_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(novel_id) DO UPDATE SET
                 signature=excluded.signature,
                 data=excluded.data,
                 updated_at=excluded.updated_at""",
            (novel_id, signature, payload, now, now),
        )


def set_usage(novel_id: str, usage_snapshot: dict[str, Any]) -> None:
    """Attach the latest usage snapshot to an existing checkpoint on failure."""
    row = _load_row(novel_id)
    if not row:
        return
    data = row["data"]
    data["usage"] = usage_snapshot
    try:
        save(novel_id, row["signature"], data)
    except Exception:
        pass


def clear(novel_id: str) -> None:
    with db.db() as conn:
        conn.execute("DELETE FROM extract_checkpoints WHERE novel_id=?", (novel_id,))
