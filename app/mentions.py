"""Resolve ``@`` references from the chat composer into prompt context."""

from __future__ import annotations

from typing import Any

from . import retrieve
from .chapters import list_chapters


def _clip(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _beat_brief(beat: dict[str, Any], limit: int = 1200) -> str:
    kind = beat.get("kind") or "trope"
    payload = beat.get("payload") or {}
    lines = [
        f"《{beat.get('novel_title', '')}》{beat.get('chapter_title', '')}"
        f" · {beat.get('kind_name') or kind} · {beat.get('title', '')}",
    ]
    if beat.get("summary"):
        lines.append(f"梗概：{beat['summary']}")
    if kind == "story":
        for i, step in enumerate((payload.get("steps") or [])[:5], 1):
            lines.append(f"剧情{i}·{step.get('title', '')}：{step.get('description', '')}")
        impact = payload.get("impact") or {}
        for label, key in (("角色影响", "characters"), ("剧情影响", "plot"), ("格局影响", "world")):
            if impact.get(key):
                lines.append(f"{label}：{impact[key]}")
    elif kind == "character":
        for label, key in (("反差", "contrast"), ("图什么", "wants"),
                           ("有啥毛病", "flaws"), ("说话习惯", "speech")):
            if payload.get(key):
                lines.append(f"{label}：{payload[key]}")
        if payload.get("traits"):
            lines.append(f"性格：{'、'.join(payload['traits'])}")
    else:
        if beat.get("mechanism"):
            lines.append(f"机制：{beat['mechanism']}")
        if beat.get("template"):
            lines.append(f"模板：{beat['template']}")
    return _clip("\n".join(lines), limit)


def resolve(draft: str, picks: list[dict[str, Any]] | None,
            message: str = "", max_items: int = 3,
            max_chars: int = 1500) -> list[dict[str, Any]]:
    """Turn UI picks and ``@chapter`` text into prompt blocks."""
    chapters = list_chapters(draft or "")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, Any]] = set()

    def add(item: dict[str, Any]) -> None:
        key = (item["type"], item.get("ref"))
        if key in seen or len(out) >= max_items:
            return
        seen.add(key)
        out.append(item)

    def push_chapter(index: int) -> None:
        if not 0 <= index < len(chapters):
            return
        ch = chapters[index]
        add({
            "type": "chapter",
            "title": ch["title"],
            "content": _clip(ch["content"], max_chars),
            "ref": index,
        })

    for pick in picks or []:
        if not isinstance(pick, dict):
            continue
        kind = str(pick.get("type") or "").lower()
        if kind == "chapter":
            try:
                push_chapter(int(pick.get("index")))
            except (TypeError, ValueError):
                continue
        elif kind == "beat":
            beat_id = str(pick.get("id") or "")
            beat = retrieve.get_beat(beat_id) if beat_id else None
            if beat:
                add({
                    "type": "beat",
                    "title": beat.get("title", ""),
                    "content": _beat_brief(beat),
                    "ref": beat_id,
                })

    # Also honour hand-typed @第3章, which skips the picker.
    for idx, ch in enumerate(chapters):
        title = ch["title"]
        if not title or title in ("全文", "（卷首）"):
            continue
        head = title.split()[0]
        if f"@{title}" in message or (len(head) >= 3 and f"@{head}" in message):
            push_chapter(idx)

    return out
