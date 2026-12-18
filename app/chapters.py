"""Chapter model derived from the manuscript text.

Drafts are stored as one text blob; chapters are the heading lines inside it.
The editor, the agent tools and the context picker all use this parser so
chapter offsets never drift between the UI and the server.
"""

from __future__ import annotations

from typing import Any

from .textproc import CHAPTER_RE, word_count


def list_chapters(text: str) -> list[dict[str, Any]]:
    """Split text into chapters with absolute offsets.

    Text before the first heading becomes a ``（卷首）`` pseudo-chapter so no
    content is dropped. A text without headings is a single chapter.
    """
    text = text or ""
    if not text.strip():
        return []

    matches = list(CHAPTER_RE.finditer(text))
    chapters: list[dict[str, Any]] = []

    if not matches:
        return [{
            "index": 0,
            "title": "全文",
            "start": 0,
            "content_start": 0,
            "end": len(text),
            "content": text,
            "word_count": word_count(text),
        }]

    if matches[0].start() > 0 and text[: matches[0].start()].strip():
        head = text[: matches[0].start()]
        chapters.append({
            "index": 0,
            "title": "（卷首）",
            "start": 0,
            "content_start": 0,
            "end": matches[0].start(),
            "content": head.strip("\n"),
            "word_count": word_count(head),
        })

    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        content_start = m.end()
        while content_start < end and text[content_start] == "\n":
            content_start += 1
        content = text[content_start:end].strip("\n")
        chapters.append({
            "index": len(chapters),
            "title": m.group(1).strip(),
            "start": start,
            "content_start": content_start,
            "end": end,
            "content": content,
            "word_count": word_count(content),
        })
    return chapters


def chapter_block(text: str, index: int) -> str:
    chapters = list_chapters(text)
    if not 0 <= index < len(chapters):
        return ""
    ch = chapters[index]
    return text[ch["start"]:ch["end"]]


def insert_chapter(text: str, title: str, content: str, after: int = -1) -> str:
    """Insert a chapter after ``after`` (append when out of range)."""
    title = (title or "").strip()
    content = (content or "").strip("\n")
    block = f"{title}\n{content}".strip("\n") if title else content
    chapters = list_chapters(text)
    if not chapters:
        return block
    if after < 0 or after >= len(chapters) - 1:
        return text.rstrip("\n") + "\n\n" + block
    at = chapters[after]["end"]
    head = text[:at].rstrip("\n")
    tail = text[at:].lstrip("\n")
    return head + "\n\n" + block + "\n\n" + tail


def delete_chapter(text: str, index: int) -> str | None:
    """Remove one chapter; returns None when it is the only chapter."""
    chapters = list_chapters(text)
    if len(chapters) <= 1 or not 0 <= index < len(chapters):
        return None
    ch = chapters[index]
    head = text[: ch["start"]].rstrip("\n")
    tail = text[ch["end"]:].lstrip("\n")
    merged = (head + "\n\n" + tail).strip("\n")
    return merged


def pick_chapters(text: str, indices: list[int], max_count: int = 3,
                  max_chars: int = 2000) -> list[dict[str, Any]]:
    """Selected chapters for the chat context, capped for prompt size."""
    chapters = list_chapters(text)
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw in indices or []:
        try:
            idx = int(raw)
        except (TypeError, ValueError):
            continue
        if idx in seen or not 0 <= idx < len(chapters):
            continue
        seen.add(idx)
        ch = chapters[idx]
        body = ch["content"]
        if len(body) > max_chars:
            body = body[:max_chars] + "…"
        out.append({
            "index": idx,
            "title": ch["title"],
            "content": body,
            "word_count": ch["word_count"],
        })
        if len(out) >= max_count:
            break
    return out
