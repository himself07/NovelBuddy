"""Story-card schema, normalization, quality and editing.

A story card is a multi-chapter blueprint meant to guide actual writing:

- at least 10 ordered plot points (steps), each with title/description/substeps;
- written in readable web-novel language, not outline jargon;
- short verbatim quotes (quotes) from the source chapters as evidence;
- goal / outcome / dual lines / impact closed-loop.

This module owns the validation rules and the edit/save path so extraction,
the UI and agent tools all share one source of truth.
"""

from __future__ import annotations

import re
from typing import Any

from . import db, embedding
from .textproc import EMBED_DIM, fts_text, local_embedding, truncate

MIN_STORY_STEPS = 10
MAX_STORY_STEPS = 16
MAX_STORY_QUOTES = 6
PHASES = ("起", "承", "转", "合")


def default_phase(index: int, total: int) -> str:
    if index <= 0:
        return "起"
    if index >= total - 1:
        return "合"
    if index == total - 2:
        return "转"
    return "承"


def normalize_quotes(raw: Any) -> list[dict[str, str]]:
    """Normalize source quotes to ``[{"chapter": "...", "text": "..."}]``."""
    if isinstance(raw, str):
        items: list[Any] = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        chapter = ""
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = str(
                item.get("text") or item.get("quote") or item.get("content") or ""
            ).strip()
            chapter = str(
                item.get("chapter") or item.get("chapter_title") or ""
            ).strip()
        else:
            continue
        text = re.sub(r"\s+", " ", text).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        entry = {"text": truncate(text, 200)}
        if chapter:
            entry["chapter"] = truncate(chapter, 60)
        out.append(entry)
        if len(out) >= MAX_STORY_QUOTES:
            break
    return out


def normalize_steps(raw: Any) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return steps
    for step in raw:
        if not isinstance(step, dict):
            continue
        title = truncate(str(step.get("title") or "").strip(), 60)
        desc = truncate(str(step.get("description") or "").strip(), 500)
        if not title or not desc:
            continue
        phase = str(step.get("phase") or "").strip()
        if phase not in PHASES:
            phase = ""
        subs_raw = step.get("substeps") or []
        if isinstance(subs_raw, str):
            subs_raw = [x.strip() for x in subs_raw.splitlines()]
        subs = [
            truncate(str(x).strip(), 160)
            for x in subs_raw
            if str(x).strip()
        ][:5]
        steps.append({
            "phase": phase,
            "title": title,
            "description": desc,
            "substeps": subs,
        })
    for i, step in enumerate(steps):
        if not step["phase"]:
            step["phase"] = default_phase(i, len(steps))
    if len(steps) > MAX_STORY_STEPS:
        steps = steps[:MAX_STORY_STEPS]
    return steps


def story_quality(card: dict[str, Any]) -> float:
    payload = card.get("payload") or {}
    steps = payload.get("steps") or []
    q = min(len(steps), MIN_STORY_STEPS) / MIN_STORY_STEPS * 30
    lengths = [len(s.get("description") or "") for s in steps]
    avg = sum(lengths) / len(lengths) if lengths else 0
    q += min(avg, 90) / 90 * 20
    phases = {str(s.get("phase") or "") for s in steps}
    if set(PHASES) <= phases:
        q += 10
    elif len(phases & set(PHASES)) >= 3:
        q += 4
    impact = payload.get("impact") or {}
    q += 4 * sum(1 for key in ("characters", "plot", "world") if impact.get(key))
    q += 5 if payload.get("goal") else 0
    outcome = payload.get("outcome") or ""
    q += 8 if len(outcome) >= 30 else (4 if outcome else 0)
    lines = payload.get("lines") or {}
    q += 5 if lines.get("bright") and lines.get("dark") else 0
    summary = card.get("summary") or ""
    q += 5 if len(summary) >= 180 else (3 if len(summary) >= 80 else 0)
    q += 5 if normalize_quotes(payload.get("quotes")) else 0
    q += 8 if card.get("source") == "llm" else 0
    title = card.get("title") or ""
    q += 4 if title and "章" not in title else 0
    return round(min(100.0, q), 1)


def _normalize_tags(raw: Any, existing: list[str] | None = None) -> list[str]:
    if raw is None:
        return list(existing or [])[:8]
    if isinstance(raw, str):
        raw = [x.strip() for x in re.split(r"[，,、]", raw) if x.strip()]
    if not isinstance(raw, list):
        return list(existing or [])[:8]
    out = [truncate(str(x).strip(), 16) for x in raw if str(x).strip()]
    return list(dict.fromkeys(out))[:8]


def build_story_update(card: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Merge an edit payload into an existing story card.

    Raises ``ValueError`` with a user-readable message on invalid input.
    """
    payload = dict(card.get("payload") or {})

    def pick(key: str, default: Any) -> Any:
        return data[key] if key in data and data[key] is not None else default

    title = str(pick("title", card.get("title") or "")).strip()
    if not title:
        raise ValueError("故事卡标题不能为空")
    summary = str(pick("summary", card.get("summary") or "")).strip()
    if not summary:
        raise ValueError("故事梗概不能为空")
    goal = str(pick("goal", payload.get("goal") or "")).strip()
    outcome = str(pick("outcome", payload.get("outcome") or "")).strip()
    if not goal:
        raise ValueError("主角目标不能为空")
    if not outcome:
        raise ValueError("最终结局不能为空")

    raw_steps = pick("steps", payload.get("steps") or [])
    steps = normalize_steps(raw_steps)
    if len(steps) < MIN_STORY_STEPS:
        raise ValueError(
            f"故事卡至少需要 {MIN_STORY_STEPS} 个剧情点（当前 {len(steps)} 个）；"
            "每个剧情点要有标题和具体剧情描述。"
        )

    lines_raw = pick("lines", payload.get("lines") or {})
    lines_in = lines_raw if isinstance(lines_raw, dict) else {}
    lines = {
        "bright": truncate(str(lines_in.get("bright") or "").strip(), 220),
        "dark": truncate(str(lines_in.get("dark") or "").strip(), 220),
    }
    impact_raw = pick("impact", payload.get("impact") or {})
    impact_in = impact_raw if isinstance(impact_raw, dict) else {}
    impact = {
        key: truncate(str(impact_in.get(key) or "").strip(), 240)
        for key in ("characters", "plot", "world")
    }

    quotes = normalize_quotes(pick("quotes", payload.get("quotes") or []))
    tags = _normalize_tags(pick("tags", card.get("tags") or []), card.get("tags"))
    try:
        intensity = int(pick("intensity", card.get("intensity") or 3))
    except (TypeError, ValueError):
        intensity = int(card.get("intensity") or 3)
    intensity = max(1, min(5, intensity))

    new_payload = {
        **payload,
        "goal": truncate(goal, 200),
        "outcome": truncate(outcome, 320),
        "steps": steps,
        "lines": lines,
        "impact": impact,
        "quotes": quotes,
    }
    updated = {
        **card,
        "title": truncate(title, 60),
        "summary": truncate(summary, 800),
        "excerpt": quotes[0]["text"] if quotes else (card.get("excerpt") or ""),
        "tags": tags,
        "intensity": intensity,
        "payload": new_payload,
    }
    raw_quality = data.get("quality")
    if raw_quality is not None:
        try:
            q = float(raw_quality)
            updated["quality"] = round(max(0.0, min(100.0, q)), 1)
        except (TypeError, ValueError):
            updated["quality"] = story_quality(updated)
    else:
        updated["quality"] = story_quality(updated)
    return updated


def story_search_text(card: dict[str, Any]) -> str:
    payload = card.get("payload") or {}
    parts: list[str] = [
        str(card.get("title") or ""),
        str(card.get("summary") or ""),
        " ".join(str(t) for t in card.get("tags") or []),
        "故事卡",
        str(payload.get("goal") or ""),
        str(payload.get("outcome") or ""),
    ]
    for step in payload.get("steps") or []:
        parts.append(str(step.get("title") or ""))
        parts.append(str(step.get("description") or ""))
        parts.extend(str(x) for x in step.get("substeps") or [])
    lines = payload.get("lines") or {}
    parts.extend(str(v) for v in lines.values())
    impact = payload.get("impact") or {}
    parts.extend(str(v) for v in impact.values())
    for quote in normalize_quotes(payload.get("quotes")):
        parts.append(quote["text"])
    return " ".join(p for p in parts if p)


def update_story_card_sync(beat_id: str, data: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Persist story-card edits and refresh FTS/local embedding; returns (card, text)."""
    with db.db() as conn:
        row = conn.execute("SELECT * FROM beats WHERE id=?", (beat_id,)).fetchone()
        card = db.row(row)
        if not card:
            raise FileNotFoundError("没有找到这张卡片，可能已被删除")
        if (card.get("kind") or "trope") != "story":
            raise ValueError("目前只支持编辑故事卡")
        updated = build_story_update(card, data)
        payload_json = db.json_dumps(updated.get("payload") or {})
        tags_json = db.json_dumps(updated.get("tags") or [])
        conn.execute(
            "UPDATE beats SET title=?, summary=?, excerpt=?, tags=?, intensity=?,"
            " quality=?, payload=? WHERE id=?",
            (
                updated["title"], updated["summary"], updated.get("excerpt") or "",
                tags_json, int(updated["intensity"]), float(updated["quality"]),
                payload_json, beat_id,
            ),
        )
        text = story_search_text(updated)
        db.sync_beat_fts(conn, beat_id, fts_text(text))
        conn.execute(
            "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id=?", (beat_id,)
        )
        db.save_embedding(
            conn, "beat", beat_id, embedding.LOCAL_MODEL,
            local_embedding(text, EMBED_DIM),
        )
        updated["payload"] = updated.get("payload") or {}
        return updated, text


async def update_story_card(beat_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Persist edits to a story card and refresh its FTS/embedding indexes."""
    _updated, text = update_story_card_sync(beat_id, data)
    vectors, model = await embedding.embed_texts([text])
    if vectors and model and model != embedding.LOCAL_MODEL:
        with db.db() as conn:
            db.save_embedding(conn, "beat", beat_id, model, vectors[0])

    from . import retrieve

    beat = retrieve.get_beat(beat_id)
    if not beat:
        raise FileNotFoundError("卡片更新后无法读取")
    return beat
